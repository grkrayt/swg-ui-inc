#!/usr/bin/env python3
"""
uiinc.py - lossless reader/editor for SWG UI script files (.inc / .ui).

SWG UI files look like XML but are not: attribute names may start with digits,
attributes may repeat, values use backslash escapes (\\< \\> \\'), and line
endings are mixed (LF, CRLF and bare CR in the same file).  A normal XML parser
either fails or rewrites the file.  This module tokenizes the raw text, keeps
byte offsets for every tag, attribute name and value, and applies edits as
text patches, so everything you did not touch stays byte-identical.

Library use:
    from uiinc import UIFile, UITree
    f = UIFile.load('ui_hud_space_radar.inc')
    n = f.find('radar.inner.square')          # dotted path, case-insensitive
    f.set_attr(n, 'Color', '#FF0000')
    f.save('out.inc')

    tree = UITree.load_root('path/to/ui_folder')   # expands <include> from ui_root.ui
    node = tree.resolve('/HudSpace.radar')          # absolute path like the client uses

CLI:
    uiinc.py tree FILE [--path P] [--depth N] [--attrs a,b,c]
    uiinc.py show FILE PATH
    uiinc.py set FILE PATH ATTR VALUE [-o OUT]
    uiinc.py del-attr FILE PATH ATTR [-o OUT]
    uiinc.py find FILE NAME_SUBSTRING
    uiinc.py diff ORIGINAL EDITED [--json]   (element-level changes)
    uiinc.py roundtrip FILE          (parse + re-emit, must be identical)
    uiinc.py clone FILE PATH NEW_NAME [--set Attr=value ...] [--before|--first] [-o OUT]
                                     (copy with children as a sibling; default right AFTER the original,
                                      i.e. drawn just below it; --first = first child = drawn on top)
    uiinc.py insert FILE PARENT SNIPPET.inc|- [--before NAME|--first] [-o OUT]
    uiinc.py delete FILE PATH [-o OUT]
    uiinc.py move FILE PATH NEW_PARENT [--before NAME|--first] [-o OUT]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple

ENC = 'latin-1'   # files are 8-bit; latin-1 round-trips every byte

# ---------------------------------------------------------------- data model


@dataclass
class Attr:
    name: str
    value: str            # raw value text between the quotes (escapes kept)
    name_start: int
    value_start: int      # offset of first char inside quotes
    value_end: int        # offset of closing quote
    quote: str


@dataclass
class Node:
    tag: str                       # element type: Page, Image, Ellipse, Data, include ...
    start: int                     # offset of '<'
    open_end: int                  # offset just after '>' of the opening tag
    end: int = -1                  # offset just after the closing tag (or open_end if self-closing)
    self_closing: bool = False
    attrs: List[Attr] = field(default_factory=list)
    children: List['Node'] = field(default_factory=list)
    parent: Optional['Node'] = None
    text: str = ''                 # raw text content (Text widgets, <include>)
    file: Optional['UIFile'] = None

    # ---- attribute access (case-insensitive, last duplicate wins like the loader)
    def get(self, name: str, default=None) -> Optional[str]:
        ln = name.lower()
        val = default
        for a in self.attrs:
            if a.name.lower() == ln:
                val = a.value
        return val

    def attr_obj(self, name: str) -> Optional[Attr]:
        ln = name.lower()
        found = None
        for a in self.attrs:
            if a.name.lower() == ln:
                found = a
        return found

    @property
    def name(self) -> str:
        return self.get('Name', '') or ''

    def path(self) -> str:
        """Dotted path of names from the top of its tree (file or expanded root)."""
        parts = []
        n: Optional[Node] = self
        while n is not None:
            if n.tag != 'include':
                parts.append(n.name)
            n = n.parent
        parts.reverse()
        return '.'.join(p for p in parts)

    def ui_path(self) -> str:
        """'/HudSpace.radar...' when attached under ui_root.ui's root page, else the file-relative path."""
        top = self
        while top.parent is not None:
            top = top.parent
        p = self.path()
        if top.file is not None and top.file.path and top.file.path.lower().endswith('.ui') and top.tag == 'Page':
            return '/' + p.split('.', 1)[1] if '.' in p else '/'
        return p

    def iter(self) -> Iterator['Node']:
        yield self
        for c in self.children:
            yield from c.iter()

    def named_children(self) -> List['Node']:
        """Children as the client sees them: <include> nodes are transparent."""
        out = []
        for c in self.children:
            if c.tag == 'include':
                out.extend(c.named_children())
            else:
                out.append(c)
        return out

    def get_child(self, dotted: str) -> Optional['Node']:
        """Port of UIPage::GetChild: tries 'a', then 'a.b', ... as the first
        segment, because names may themselves contain dots."""
        seps = [i for i, ch in enumerate(dotted) if ch == '.'] + [len(dotted)]
        for cut in seps:
            head, rest = dotted[:cut], dotted[cut + 1:]
            for c in self.named_children():
                if c.name.lower() == head.lower():
                    if cut == len(dotted):
                        return c
                    r = c.get_child(rest)
                    if r is not None:
                        return r
        return None

    def __repr__(self):
        return f'<{self.tag} {self.name!r} @{self.start}>'


# ---------------------------------------------------------------- tokenizer

_name_re = re.compile(r'[A-Za-z0-9_.\-:]+')
_attr_re = re.compile(r'[^\s=/>\'"]+')
_ws = ' \t\r\n'


class ParseError(Exception):
    pass


def _skip_ws(s: str, i: int) -> int:
    n = len(s)
    while i < n and s[i] in _ws:
        i += 1
    return i


def _read_quoted(s: str, i: int) -> Tuple[int, int]:
    """s[i] is a quote; returns (value_start, closing_quote_index). Backslash escapes."""
    q = s[i]
    j = i + 1
    n = len(s)
    while j < n:
        c = s[j]
        if c == '\\':
            j += 2
            continue
        if c == q:
            return i + 1, j
        j += 1
    raise ParseError(f'unterminated quote at {i}')


def parse(text: str, uifile: 'UIFile' = None) -> List[Node]:
    roots: List[Node] = []
    stack: List[Node] = []
    i, n = 0, len(text)
    while i < n:
        lt = text.find('<', i)
        if lt < 0:
            break
        # text before tag belongs to current element
        if stack and lt > i:
            stack[-1].text += text[i:lt]
        # escaped '<' inside text content: \<  -> keep scanning
        # (an even number of backslashes is escaped backslashes, and the '<' is a real tag)
        if (lt - len(text[i:lt].rstrip('\\')) - i) % 2:
            if stack:
                stack[-1].text += '<'
            i = lt + 1
            continue
        if text.startswith('<!--', lt):
            e = text.find('-->', lt)
            i = n if e < 0 else e + 3
            continue
        if text.startswith('</', lt):
            gt = text.find('>', lt)
            tag = text[lt + 2:gt].strip()
            if not stack:
                raise ParseError(f'unexpected </{tag}> at {lt}')
            # tolerate case differences
            node = stack.pop()
            if node.tag.lower() != tag.lower():
                raise ParseError(f'mismatched </{tag}> at {lt}, open was <{node.tag}> at {node.start}')
            node.end = gt + 1
            i = gt + 1
            continue
        m = _name_re.match(text, lt + 1)
        if not m:
            raise ParseError(f'bad tag at {lt}: {text[lt:lt+30]!r}')
        node = Node(tag=m.group(0), start=lt, open_end=-1, file=uifile)
        j = m.end()
        while True:
            j = _skip_ws(text, j)
            if j >= n:
                raise ParseError(f'unterminated tag at {lt}')
            if text.startswith('/>', j):
                node.self_closing = True
                node.open_end = node.end = j + 2
                break
            if text[j] == '>':
                node.open_end = j + 1
                break
            am = _attr_re.match(text, j)
            if not am:
                raise ParseError(f'bad attribute at {j}: {text[j:j+30]!r}')
            k = _skip_ws(text, am.end())
            if k >= n or text[k] != '=':
                # valueless attribute; keep as empty
                node.attrs.append(Attr(am.group(0), '', j, k, k, ''))
                j = k
                continue
            k = _skip_ws(text, k + 1)
            if text[k] in '\'"':
                vs, ve = _read_quoted(text, k)
                node.attrs.append(Attr(am.group(0), text[vs:ve], j, vs, ve, text[k]))
                j = ve + 1
            else:
                vm = re.compile(r'[^\s>/]+').match(text, k)
                node.attrs.append(Attr(am.group(0), vm.group(0), j, k, vm.end(), ''))
                j = vm.end()
        if stack:
            node.parent = stack[-1]
            stack[-1].children.append(node)
        else:
            roots.append(node)
        if not node.self_closing:
            stack.append(node)
        i = node.open_end
    if stack:
        raise ParseError(f'unclosed <{stack[-1].tag} {stack[-1].name!r}> at {stack[-1].start}')
    return roots


# ---------------------------------------------------------------- file + edits

class UIFile:
    def __init__(self, text: str, path: str = None):
        self.text = text
        self.path = path
        self.roots = parse(text, self)
        self._patches: List[Tuple[int, int, str]] = []

    @classmethod
    def load(cls, path: str) -> 'UIFile':
        with open(path, 'rb') as fh:
            return cls(fh.read().decode(ENC), path)

    def save(self, path: str = None):
        self.commit()
        try:
            data = self.text.encode(ENC)        # before the file is opened: opening it for writing empties it
        except UnicodeEncodeError as ex:
            raise ValueError(f'{self.text[ex.start]!r} cannot be stored: UI files hold 8-bit (latin-1) text only. '
                             f'Nothing was written') from ex
        with open(path or self.path, 'wb') as fh:
            fh.write(data)

    # -- navigation
    def iter(self) -> Iterator[Node]:
        """Every element of THIS file (does not descend into expanded <include>s)."""
        stack = list(reversed(self.roots))
        while stack:
            n = stack.pop()
            yield n
            if n.tag != 'include':
                stack.extend(reversed(n.children))

    def find(self, dotted: str) -> Optional[Node]:
        """Path relative to the file's top-level element(s). The first segment may
        name a top-level element; e.g. 'radar.altRadarFg.stations'."""
        fake = Node(tag='__file__', start=0, open_end=0, children=self.roots)
        return fake.get_child(dotted)

    def find_all(self, substr: str) -> List[Node]:
        s = substr.lower()
        return [n for n in self.iter() if s in n.name.lower()]

    # -- formatting helpers
    def _line_ending_near(self, pos: int) -> str:
        e = self.text.find('\n', pos)
        if e > 0 and self.text[e - 1] == '\r':
            return '\r\n'
        if e < 0:
            r = self.text.find('\r', pos)
            if r >= 0:
                return '\r'
        return '\n'

    def _indent_of_line(self, pos: int) -> str:
        ls = max(self.text.rfind('\n', 0, pos), self.text.rfind('\r', 0, pos)) + 1
        m = re.match(r'[ \t]*', self.text[ls:])
        return m.group(0)

    def _insert_lines(self, block: str, parent: Node, before: Node = None):
        """Queue whole lines (ending in a line break) in front of `before`, or of the parent's closing tag. When that
        tag does not start its own line, the line is split there: the start of the line may lie outside the parent."""
        pos = before.start if before is not None else self.text.rfind('</', 0, parent.end)
        ls = max(self.text.rfind('\n', 0, pos), self.text.rfind('\r', 0, pos)) + 1
        if self.text[ls:pos].strip() == '':
            self._queue(ls, ls, block)
        else:
            ind = self._indent_of_line(parent.start) + ('\t' if before is not None else '')
            self._queue(pos, pos, self._line_ending_near(parent.start) + block + ind)

    # -- edit primitives (queued, applied by commit())
    def _queue(self, start: int, end: int, new: str):
        self._patches.append((start, end, new))

    def set_attr(self, node: Node, name: str, value: str, raw: bool = False):
        """Change an attribute (all duplicates) or add it in sorted position.
        `value` is the LOGICAL value (what the client sees); it is escaped for you.
        Pass raw=True to write file text verbatim."""
        value = value if raw else escape_value(value)
        hits = [a for a in node.attrs if a.name.lower() == name.lower()]
        if hits:
            for a in hits:
                if a.quote:
                    self._queue(a.value_start, a.value_end, value)
                elif a.value:                   # Name=x: the new value may need the quotes
                    self._queue(a.value_start, a.value_end, f"'{value}'")
                else:                           # a name without a value
                    end = a.name_start + len(a.name)
                    self._queue(end, end, f"='{value}'")
            return
        self.add_attr(node, name, value, escaped=True)

    def add_attr(self, node: Node, name: str, value: str, escaped=False):
        """Add an attribute even if one with that name exists (duplicates are applied in order)."""
        if not escaped:
            value = escape_value(value)
        nl = self._line_ending_near(node.start)
        if node.attrs:
            ind = self._indent_of_line(node.attrs[0].name_start)
            # alphabetical (case-insensitive) insert, matching the editor's output
            after = None
            for a in node.attrs:
                if a.name.lower() < name.lower():
                    after = a
            if after is None:
                pos = node.attrs[0].name_start
                self._queue(pos, pos, f"{name}='{value}'{nl}{ind}")
            else:
                pos = after.value_end + 1 if after.quote else \
                    after.value_end if after.value else after.name_start + len(after.name)
                self._queue(pos, pos, f"{nl}{ind}{name}='{value}'")
        else:
            ind = self._indent_of_line(node.start) + '\t'
            pos = node.start + 1 + len(node.tag)
            self._queue(pos, pos, f"{nl}{ind}{name}='{value}'")

    def del_attr(self, node: Node, name: str):
        for a in node.attrs:
            if a.name.lower() == name.lower():
                # remove from the start of the line to the end of the value's quote
                ls = max(self.text.rfind('\n', 0, a.name_start), self.text.rfind('\r', 0, a.name_start)) + 1
                if self.text[ls:a.name_start].strip() == '':
                    # also eat the preceding line break
                    s = ls
                    while s > 0 and self.text[s - 1] in '\r\n':
                        s -= 1
                        if self.text[s] == '\n' and s > 0 and self.text[s - 1] == '\r':
                            s -= 1
                        break
                    self._queue(s, a.value_end + (1 if a.quote else 0), '')
                else:
                    self._queue(a.name_start, a.value_end + (1 if a.quote else 0), '')

    def set_text(self, node: Node, text: str, raw: bool = False):
        """Replace the text content of an element (e.g. <Text ...>content</Text>)."""
        if node.self_closing:
            raise ValueError('element has no content; use set_attr(node, "LocalText", ...)')
        close = self.text.rfind('</', 0, node.end)
        self._queue(node.open_end, close, text if raw else escape_text(text))

    def rename(self, node: Node, new_name: str):
        self.set_attr(node, 'Name', new_name)

    def delete_node(self, node: Node):
        ls = max(self.text.rfind('\n', 0, node.start), self.text.rfind('\r', 0, node.start)) + 1
        s = ls if self.text[ls:node.start].strip() == '' else node.start
        e = node.end
        # eat the trailing line break
        if self.text.startswith('\r\n', e):
            e += 2
        elif e < len(self.text) and self.text[e] in '\r\n':
            e += 1
        self._queue(s, e, '')

    def insert_child(self, parent: Node, snippet: str, before: Node = None):
        """Insert raw markup as the last child (or before a given sibling).
        The snippet is re-indented to the parent's depth + 1 and uses the
        file's local line ending. Lines inside an attribute value (multi-line
        scripts, tooltips) are not re-indented: that would change the value."""
        nl = self._line_ending_near(parent.start)
        base = self._indent_of_line(parent.start) + '\t'
        snippet = snippet.strip('\r\n').replace('\r\n', '\n').replace('\r', '\n')
        lines = snippet.split('\n')
        try:
            spans = [(a.value_start, a.value_end) for r in parse(snippet, None) for n in r.iter() for a in n.attrs]
        except Exception:  # noqa: BLE001 - not parseable on its own: treat every line as markup
            spans = []
        starts, pos = [], 0
        for l in lines:
            starts.append(pos)
            pos += len(l) + 1
        keep = [any(a < p <= b for a, b in spans) for p in starts]      # line begins inside a value
        # strip common leading indentation
        ind = [len(l) - len(l.lstrip('\t ')) for l, k in zip(lines, keep) if l.strip() and not k]
        if len(ind) > 1 and ind[0] == 0 and min(ind[1:]) > 0:
            # block copied without its first-line indent: children are one level deeper
            common = min(ind[1:]) - 1
            lines = [lines[0]] + [l[common:] if l.strip() and not k else l for l, k in zip(lines[1:], keep[1:])]
            common = 0
        else:
            common = min(ind, default=0)
        body = nl.join(l if k else base + l[common:] if l.strip() else '' for l, k in zip(lines, keep))
        if parent.self_closing:
            raise ValueError('parent is self-closing; convert it first')
        self._insert_lines(body + nl, parent, before)

    def raw(self, node: Node, with_indent: bool = False) -> str:
        """Markup of an element. with_indent=True includes the leading whitespace
        of its first line, so insert_child() can re-indent the whole block."""
        s = node.start
        if with_indent:
            ls = max(self.text.rfind('\n', 0, s), self.text.rfind('\r', 0, s)) + 1
            if self.text[ls:s].strip() == '':
                s = ls
        return self.text[s:node.end]

    def move_node(self, node: Node, new_parent: Node, before: Node = None):
        """Move an element (with its subtree) under new_parent, optionally before a sibling.
        Order matters: the first child in the file is drawn ON TOP, and some code
        picks children by index. Only indentation of tag/attribute lines is shifted;
        text inside attribute values (multi-line OnEnable scripts etc.) is never touched."""
        if new_parent.self_closing:
            raise ValueError('parent is self-closing')
        ls = max(self.text.rfind('\n', 0, node.start), self.text.rfind('\r', 0, node.start)) + 1
        old_ind = self.text[ls:node.start]
        if old_ind.strip():
            raise ValueError('element does not start its own line')
        if before is not None:
            new_ind = self._indent_of_line(before.start)
        elif new_parent.children:
            new_ind = self._indent_of_line(new_parent.children[-1].start)
        else:
            new_ind = self._indent_of_line(new_parent.start) + '\t'
        # protected spans: attribute values and text content inside the moved subtree
        prot = []
        for n in node.iter():
            for a in n.attrs:
                prot.append((a.value_start, a.value_end))
        e = node.end
        nl = ''
        if self.text.startswith('\r\n', e):
            nl = '\r\n'
        elif e < len(self.text) and self.text[e] in '\r\n':
            nl = self.text[e]
        block = self.text[ls:e]
        out, pos = [], ls
        for line in re.split(r'(?<=\n)|(?<=\r)(?!\n)', block):
            if not line:
                continue
            inside = any(a < pos <= b for a, b in prot)
            if not inside and line.startswith(old_ind):
                line = new_ind + line[len(old_ind):]
            out.append(line)
            pos += len(line) if inside or not line.startswith(new_ind) else len(line) - len(new_ind) + len(old_ind)
        moved = ''.join(out) + (nl or self._line_ending_near(new_parent.start))
        self.delete_node(node)
        self._insert_lines(moved, new_parent, before)

    def commit(self):
        if not self._patches:
            return
        ps = sorted(self._patches, key=lambda p: (p[0], p[1]))
        for a, b in zip(ps, ps[1:]):
            if b[0] < a[1]:
                raise ValueError(f'overlapping edits at {a[:2]} and {b[:2]}')
        out, last = [], 0
        for s, e, new in ps:
            out.append(self.text[last:s])
            out.append(new)
            last = e
        out.append(self.text[last:])
        self.text = ''.join(out)
        self._patches = []
        self.roots = parse(self.text, self)


def escape_value(v: str) -> str:
    """Logical value -> file text inside '...'. The loader drops one backslash before
    ANY character, so a literal backslash (e.g. the text colour code \\#FF0000) must be
    written doubled, and quotes / angle brackets escaped."""
    out = []
    for ch in v:
        if ch in "\\<>'":
            out.append('\\' + ch)
        else:
            out.append(ch)
    return ''.join(out)


def escape_text(v: str) -> str:
    """Logical text -> element content (between tags)."""
    return v.replace('\\', '\\\\').replace('<', '\\<')


def unescape_value(v: str) -> str:
    return re.sub(r'\\(.)', r'\1', v)


# ---------------------------------------------------------------- whole-UI tree

class UITree:
    """ui_root.ui with every <include> expanded in place, like the client loads it."""

    def __init__(self, folder: str, root_file: str = 'ui_root.ui', overrides: Dict[str, str] = None):
        self.folder = folder
        # overrides: {'ui_hud_space_radar.inc': '/path/to/edited.inc'} - load these instead
        self.overrides = {k.lower(): v for k, v in (overrides or {}).items()}
        self.files: Dict[str, UIFile] = {}
        self.missing: List[str] = []
        rf = self._file(root_file)
        self.root = rf.roots[0]
        self.root_file = rf
        self._expand(self.root)

    @classmethod
    def load_root(cls, folder: str, root_file: str = 'ui_root.ui', overrides: Dict[str, str] = None) -> 'UITree':
        return cls(folder, root_file, overrides)

    def _file(self, name: str) -> Optional[UIFile]:
        key = name.lower()
        if key in self.files:
            return self.files[key]
        p = self.overrides.get(key) or os.path.join(self.folder, name)
        if not os.path.exists(p):
            # case-insensitive lookup
            for f in os.listdir(self.folder):
                if f.lower() == key:
                    p = os.path.join(self.folder, f)
                    break
            else:
                self.missing.append(name)
                self.files[key] = None
                return None
        uf = UIFile.load(p)
        self.files[key] = uf
        return uf

    def _expand(self, node: Node, depth=0):
        for c in list(node.children):
            if c.tag == 'include':
                fname = c.text.strip()
                uf = self._file(fname)
                if uf is not None:
                    c.children = uf.roots
                    for r in uf.roots:
                        r.parent = c
                    for r in uf.roots:
                        self._expand(r, depth + 1)
            else:
                self._expand(c, depth + 1)

    def resolve(self, path: str, frm: Node = None) -> Optional[Node]:
        """Port of UIBaseObject::GetObjectFromPath."""
        if not path:
            return None
        if path.startswith('/'):
            return self.root.get_child(path[1:])
        n = frm
        while n is not None:
            if n.tag == 'include':
                n = n.parent
                continue
            if path.lower() == 'this' or path.lower() == n.name.lower():
                return n
            r = n.get_child(path)
            if r is not None:
                return r
            n = n.parent
        return None

    @staticmethod
    def full_path(n: Node) -> str:
        parts = []
        while n is not None and n.parent is not None:
            if n.tag != 'include':
                parts.append(n.name)
            n = n.parent
        return '/' + '.'.join(reversed(parts))


# ---------------------------------------------------------------- CLI

def _fmt_attrs(n: Node, keys) -> str:
    out = []
    for k in keys:
        v = n.get(k)
        if v is not None:
            out.append(f'{k}={v}')
    return ' '.join(out)


DEFAULT_KEYS = ['Location', 'Size', 'PackLocation', 'PackSize', 'Visible', 'Enabled',
                'SourceResource', 'SourceRect', 'Style', 'Color']


def cmd_tree(a):
    f = UIFile.load(a.file)
    keys = a.attrs.split(',') if a.attrs else DEFAULT_KEYS
    tops = [f.find(a.path)] if a.path else f.roots
    if tops == [None]:
        sys.exit(f'path not found: {a.path}')

    def rec(n: Node, d: int):
        if a.depth is not None and d > a.depth:
            return
        if n.tag == 'Data' and n.name == 'CodeData' and not a.codedata:
            print('  ' * d + f'[CodeData: {len(n.attrs) - 1} bindings]')
            return
        label = n.text.strip() if n.tag == 'include' else n.name
        print('  ' * d + f'{n.tag} {label}  {_fmt_attrs(n, keys)}')
        for c in n.children:
            rec(c, d + 1)
    for t in tops:
        rec(t, 0)


def cmd_show(a):
    f = UIFile.load(a.file)
    n = f.find(a.path)
    if not n:
        sys.exit(f'path not found: {a.path}')
    print(f.raw(n) if a.full else f.text[n.start:n.open_end])


def cmd_set(a):
    f = UIFile.load(a.file)
    n = f.find(a.path)
    if not n:
        sys.exit(f'path not found: {a.path}')
    f.set_attr(n, a.attr, a.value)
    f.save(a.o or a.file)
    print(f'set {a.path}.{a.attr} = {a.value}')


def cmd_del_attr(a):
    f = UIFile.load(a.file)
    n = f.find(a.path)
    if not n:
        sys.exit(f'path not found: {a.path}')
    f.del_attr(n, a.attr)
    f.save(a.o or a.file)


def cmd_find(a):
    f = UIFile.load(a.file)
    for n in f.find_all(a.name):
        print(f'{n.tag:10} {n.path()}')


def _keyed(f: 'UIFile'):
    """{key: node} with key = dotted path + '#n' for duplicate sibling names."""
    out = {}

    def rec(n, prefix):
        seen = {}
        for c in n.children:
            if c.tag == 'include':
                label = 'include:' + c.text.strip()
            else:
                label = c.name or ('(' + c.tag + ')')
            k = label.lower()
            seen[k] = seen.get(k, 0) + 1
            key = (prefix + '.' if prefix else '') + label + (f'#{seen[k]}' if seen[k] > 1 else '')
            out[key] = c
            if c.tag != 'include':
                rec(c, key)
    rec(Node(tag='__file__', start=0, open_end=0, children=f.roots), '')
    return out


def diff_files(fa: 'UIFile', fb: 'UIFile'):
    """Element-level differences: list of (kind, key, detail)."""
    A, B = _keyed(fa), _keyed(fb)
    res = []
    for k, n in A.items():
        if k not in B:
            res.append(('removed', k, n.tag))
    for k, n in B.items():
        if k not in A:
            res.append(('added', k, n.tag))
            continue
        o = A[k]
        if o.tag != n.tag:
            res.append(('type', k, f'{o.tag} -> {n.tag}'))
        oa = {x.name.lower(): (x.name, x.value) for x in o.attrs}
        na = {x.name.lower(): (x.name, x.value) for x in n.attrs}
        for an in sorted(set(oa) | set(na)):
            ov, nv = oa.get(an), na.get(an)
            if ov is None:
                res.append(('attr+', k, f"{nv[0]}='{nv[1]}'"))
            elif nv is None:
                res.append(('attr-', k, f"{ov[0]}='{ov[1]}'"))
            elif ov[1] != nv[1]:
                res.append(('attr', k, f"{nv[0]}: '{ov[1]}' -> '{nv[1]}'"))
        if o.text.strip() != n.text.strip() and not o.children and not n.children:
            res.append(('text', k, f"{o.text.strip()!r} -> {n.text.strip()!r}"))
        # order among siblings
        if o.parent is not None and n.parent is not None:
            os_ = [c.name.lower() for c in o.parent.children if c.tag != 'include']
            ns_ = [c.name.lower() for c in n.parent.children if c.tag != 'include']
            if o.name and os_.index(o.name.lower()) != ns_.index(n.name.lower()) and sorted(os_) == sorted(ns_):
                res.append(('order', k, f'position {os_.index(o.name.lower())} -> {ns_.index(n.name.lower())} '
                                        f'(earlier = drawn on top)'))
    return res


def cmd_diff(a):
    fa, fb = UIFile.load(a.a), UIFile.load(a.b)
    res = diff_files(fa, fb)
    if a.json:
        import json
        print(json.dumps([{'kind': k, 'element': e, 'detail': d} for k, e, d in res], indent=1))
        return
    if not res:
        print('no element-level differences')
    for k, e, d in res:
        print(f'{k:8} {e}  {d}')


def cmd_roundtrip(a):
    f = UIFile.load(a.file)
    f._queue(0, 0, '')
    f.commit()
    orig = open(a.file, 'rb').read().decode(ENC)
    print('identical' if orig == f.text else 'DIFFERENT')
    sys.exit(0 if orig == f.text else 1)


def _siblings(n):
    return [c for c in n.parent.children] if n.parent is not None else []


def _apply_sets(f, node, sets):
    for kv in sets or []:
        k, _, v = kv.partition('=')
        if not k:
            sys.exit(f'bad --set {kv!r} (use Attr=value)')
        f.set_attr(node, k, v)


def cmd_clone(a):
    """Copy an element (with its children) as a sibling, renamed, optionally edited."""
    f = UIFile.load(a.file)
    n = f.find(a.path)
    if not n:
        sys.exit(f'path not found: {a.path}')
    if n.parent is None:
        sys.exit('cannot clone a top-level element')
    if any((c.name or '').lower() == a.new_name.lower() for c in n.parent.children):
        sys.exit(f"a sibling named '{a.new_name}' already exists (the first match in file order would win)")
    sub = UIFile(f.raw(n, with_indent=True))
    r = sub.roots[0]
    if r.get('Name') is None:
        sub.add_attr(r, 'Name', a.new_name)
    else:
        sub.set_attr(r, 'Name', a.new_name)
    _apply_sets(sub, r, a.set)
    sub.commit()
    sib = _siblings(n)
    if a.first:
        before = next((c for c in sib if c.tag != 'include'), None)
    elif a.before:
        before = n
    else:                                   # default: right after the original (drawn just BELOW it)
        i = sib.index(n)
        before = sib[i + 1] if i + 1 < len(sib) else None
    f.insert_child(n.parent, sub.text, before=before)
    f.save(a.o or a.file)
    where = 'first child (drawn on top)' if a.first else ('before the original (drawn above it)' if a.before
                                                            else 'after the original (drawn below it)')
    print(f"cloned {a.path} -> {a.new_name}, {where}")


def cmd_insert(a):
    """Insert markup from a file (or '-' = stdin) as a child of PARENT."""
    f = UIFile.load(a.file)
    par = f.find(a.parent)
    if not par:
        sys.exit(f'path not found: {a.parent}')
    snippet = sys.stdin.read() if a.snippet == '-' else open(a.snippet, encoding=ENC).read()
    sub = UIFile(snippet)
    names = [(r.name or '').lower() for r in sub.roots if r.name]
    clash = [c.name for c in par.children if (c.name or '').lower() in names]
    if clash:
        sys.exit(f'parent already has children named {clash}')
    before = None
    if a.first:
        before = next((c for c in par.children if c.tag != 'include'), None)
    elif a.before:
        before = next((c for c in par.children if (c.name or '').lower() == a.before.lower()), None)
        if before is None:
            sys.exit(f'no child named {a.before!r} under {a.parent}')
    f.insert_child(par, snippet, before=before)
    f.save(a.o or a.file)
    print(f'inserted {len(sub.roots)} element(s) {names} into {a.parent}')


def cmd_delete(a):
    f = UIFile.load(a.file)
    n = f.find(a.path)
    if not n:
        sys.exit(f'path not found: {a.path}')
    f.delete_node(n)
    f.save(a.o or a.file)
    print(f'deleted {a.path} (check validate.py: code may look it up by name)')


def cmd_move(a):
    f = UIFile.load(a.file)
    n, par = f.find(a.path), f.find(a.parent)
    if not n or not par:
        sys.exit('path not found')
    before = None
    if a.first:
        before = next((c for c in par.children if c.tag != 'include' and c is not n), None)
    elif a.before:
        before = next((c for c in par.children if (c.name or '').lower() == a.before.lower()), None)
        if before is None:
            sys.exit(f'no child named {a.before!r} under {a.parent}')
    f.move_node(n, par, before)
    f.save(a.o or a.file)
    print(f'moved {a.path} into {a.parent}' + (f' before {before.name}' if before is not None else ' (last = drawn first/bottom)'))


def main():
    import signal
    if hasattr(signal, 'SIGPIPE'):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)      # quiet when piped into head
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    t = sp.add_parser('tree'); t.add_argument('file'); t.add_argument('--path'); t.add_argument('--depth', type=int)
    t.add_argument('--attrs'); t.add_argument('--codedata', action='store_true'); t.set_defaults(fn=cmd_tree)
    s = sp.add_parser('show'); s.add_argument('file'); s.add_argument('path'); s.add_argument('--full', action='store_true'); s.set_defaults(fn=cmd_show)
    s = sp.add_parser('set'); s.add_argument('file'); s.add_argument('path'); s.add_argument('attr'); s.add_argument('value'); s.add_argument('-o'); s.set_defaults(fn=cmd_set)
    s = sp.add_parser('del-attr'); s.add_argument('file'); s.add_argument('path'); s.add_argument('attr'); s.add_argument('-o'); s.set_defaults(fn=cmd_del_attr)
    s = sp.add_parser('find'); s.add_argument('file'); s.add_argument('name'); s.set_defaults(fn=cmd_find)
    s = sp.add_parser('diff'); s.add_argument('a'); s.add_argument('b'); s.add_argument('--json', action='store_true'); s.set_defaults(fn=cmd_diff)
    s = sp.add_parser('roundtrip'); s.add_argument('file'); s.set_defaults(fn=cmd_roundtrip)
    s = sp.add_parser('clone', help='copy an element as a renamed sibling')
    s.add_argument('file'); s.add_argument('path'); s.add_argument('new_name')
    s.add_argument('--set', action='append', help='Attr=value on the copy (repeatable)')
    g = s.add_mutually_exclusive_group(); g.add_argument('--before', action='store_true'); g.add_argument('--first', action='store_true')
    s.add_argument('-o'); s.set_defaults(fn=cmd_clone)
    s = sp.add_parser('insert', help='insert markup (file or -) as a child')
    s.add_argument('file'); s.add_argument('parent'); s.add_argument('snippet')
    g = s.add_mutually_exclusive_group(); g.add_argument('--before'); g.add_argument('--first', action='store_true')
    s.add_argument('-o'); s.set_defaults(fn=cmd_insert)
    s = sp.add_parser('delete'); s.add_argument('file'); s.add_argument('path'); s.add_argument('-o'); s.set_defaults(fn=cmd_delete)
    s = sp.add_parser('move'); s.add_argument('file'); s.add_argument('path'); s.add_argument('parent')
    g = s.add_mutually_exclusive_group(); g.add_argument('--before'); g.add_argument('--first', action='store_true')
    s.add_argument('-o'); s.set_defaults(fn=cmd_move)
    a = p.parse_args()
    try:
        a.fn(a)
    except ValueError as ex:
        sys.exit(f'error: {ex}')


if __name__ == '__main__':
    main()
