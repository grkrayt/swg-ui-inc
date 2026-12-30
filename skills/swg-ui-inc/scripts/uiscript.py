#!/usr/bin/env python3
"""
uiscript.py - port of the client's UI script engine (UIScriptEngine) for OnShow/OnHide/OnSizeChanged/... scripts.

Library:
    run(script, get, set_)      execute like the client. get(path) -> str or None, set_(path, value) -> None
    lint(script)                problems the client never reports, as (line_no, level, message)
    assignments(script)         [(line_no, path)] of every property the script assigns
    literals(script)            {path: value} of the plain 'path = value' lines

CLI:
    uiscript.py lint FILE.inc            check every On* script in a file
    uiscript.py eval 'a = 1 + 2'         show what each line assigns (paths evaluate to themselves)

Engine rules that surprise people (UIScriptEngine.cpp):
  * tokens split at the characters ()+-*/&|!=? and at spaces. So /abs.path and ../x must be quoted,
    a negative number must be quoted ("-0.25"), and < > ^ need spaces around them; <= and >= only work quoted.
  * operators of equal rank group from the RIGHT: a - b - c is a - (b - c). One operator per statement is safest.
  * everything after a closing ')' is dropped.
  * + - * / ^ calculate with 32-bit floats and write their result with 2 decimals (x / 0 is 0); a literal is passed on
    as written. == and != compare text, ignoring case.
  * a path that does not resolve evaluates to its own text.
"""
from __future__ import annotations

import functools
import re
import struct
import sys

OPERATOR_CHARS = '()+-*/&|!=?'
PREC = {'^': 1, '*': 1, '/': 1, '+': 2, '-': 2, '<': 3, '<=': 3, '>': 3, '>=': 3,
        '==': 4, '!=': 4, '&&': 5, '||': 6, '=': 7, '?': 8}


class ScriptError(ValueError):
    pass


@functools.lru_cache(maxsize=256)
def tokenize(script: str):
    """-> [(line_no, [(token, was_quoted), ...]), ...]  (UIScriptEngine::Tokenize). Cached: do not change the result."""
    out, cur, tok, quote, comment, line = [], [], '', '', False, 1

    def push(quoted=False):
        nonlocal tok
        cur.append((tok, quoted))
        tok = ''

    for c in script.replace('\r\n', '\n').replace('\r', '\n'):
        if c == '\n':
            if quote:
                raise ScriptError(f'line {line}: unclosed quotation')
            if tok:
                push()
            if cur:
                out.append((line, cur))
                cur = []
            comment = False
            line += 1
            continue
        if comment:
            continue
        if c == '#':
            comment = True
            continue
        if quote:
            if c == quote:
                push(True)
                quote = ''
            else:
                tok += c
            continue
        if c.isspace():
            if tok:
                push()
            continue
        if tok:
            if c in OPERATOR_CHARS:
                joins = (c == '&' and tok == '&') or (c == '|' and tok == '|') or (c == '=' and tok in ('=', '!'))
                if not joins:
                    push()
            elif tok[0] in OPERATOR_CHARS:
                push()
        if c in '\'"':
            quote = c
            continue
        tok += c
    if quote:
        raise ScriptError(f'line {line}: unclosed quotation')
    if tok:
        push()
    if cur:
        out.append((line, cur))
    return out


class Tree:
    __slots__ = ('value', 'lhs', 'rhs', 'parent')

    def __init__(self, value):
        self.value, self.lhs, self.rhs, self.parent = value, None, None, None


def build(tokens):
    """tokens: list of str -> expression tree (UIScriptEngine::BuildExpressionTree)."""
    root, i = None, 0

    def rightmost(n):
        while n.rhs is not None:
            n = n.rhs
        return n

    while i < len(tokens):
        s = tokens[i]
        if s == '(':
            sub, depth = [], 0
            i += 1
            while i < len(tokens):
                if tokens[i] == ')':
                    if depth == 0:
                        break
                    depth -= 1
                elif tokens[i] == '(':
                    depth += 1
                sub.append(tokens[i])
                i += 1
            child = build(sub)
            if root is None or child is None:
                return root or child
            if root.lhs is None:
                root.lhs = child
                child.parent = root
            else:
                r = rightmost(root)
                r.rhs = child
                child.parent = r
            return root                       # the client returns here: the rest of the line is lost
        if s == ')':
            raise ScriptError("unmatched ')'")
        if root is None:
            root = Tree(s)
            i += 1
            continue
        r = rightmost(root)
        if r.value == '!':
            if r.lhs is not None:
                n = Tree(s)
                n.lhs, n.parent = r, r.parent
                if n.parent is not None:
                    n.parent.rhs = n
                else:
                    root = n
                r.parent = n
            else:
                r.lhs = Tree(s)
                r.lhs.parent = r
        else:
            p, prec = None, PREC.get(s, 0)
            if prec:
                p = root
                while p is not None:
                    if prec > PREC.get(p.value, 0):
                        n = Tree(s)
                        n.lhs, n.parent = p, p.parent
                        if p.parent is not None:
                            p.parent.rhs = n
                        p.parent = n
                        if p is root:
                            root = n
                        break
                    p = p.rhs
            if p is None:
                n = Tree(s)
                r.rhs, n.parent = n, r
        i += 1
    return root


def _f32(x):
    """The client's float. It decides roundings such as 0.37 / 2 = 0.19."""
    try:
        return struct.unpack('f', struct.pack('f', x))[0]
    except OverflowError:
        return float('inf') if x > 0 else float('-inf')


def _num(v):
    """UIUtils::ParseFloat: leading spaces, '-', digits and dots; 0 when it is not a number."""
    m = re.match(r'\s*(-?[\d.]+)\s*$', v or '')
    try:
        return _f32(float(m.group(1))) if m else 0.0
    except ValueError:
        return 0.0


def _atof(v):
    m = re.match(r'\s*[-+]?(\d+\.?\d*|\.\d+)', v or '')
    return _f32(float(m.group(0))) if m else 0.0


def evaluate(e, get, set_):
    """UIScriptEngine::Evaluate. False stops the whole script, as in the client."""
    if e is None:
        return True
    s = e.value
    if s == '?':
        if e.lhs is None or e.rhs is None:
            return False
        if not evaluate(e.lhs, get, set_):
            return False
        if e.lhs.value.lower() != 'true':
            return True
        return evaluate(e.rhs, get, set_)
    if not evaluate(e.rhs, get, set_):
        return False
    both = e.lhs is not None and e.rhs is not None
    if s == '=':
        if both:
            set_(e.lhs.value, e.rhs.value)
            e.value = e.rhs.value
        return True
    if not evaluate(e.lhs, get, set_):
        return False
    a, b = (e.lhs.value if e.lhs else ''), (e.rhs.value if e.rhs else '')

    def flag(v):
        e.value = 'true' if v else 'false'
    if s == '!':
        if e.lhs is not None:
            flag(a.lower() != 'true')
    elif s in PREC:
        if both:
            if s == '==':
                flag(a.lower() == b.lower())
            elif s == '!=':
                flag(a.lower() != b.lower())
            elif s in ('<', '<=', '>', '>='):
                x, y = _atof(a), _atof(b)
                flag({'<': x < y, '<=': x <= y, '>': x > y, '>=': x >= y}[s])
            elif s == '&&':
                flag(a.lower() == 'true' and b.lower() == 'true')
            elif s == '||':
                flag(a.lower() == 'true' or b.lower() == 'true')
            else:
                x, y = _num(a), _num(b)
                if s == '/' and y == 0:
                    e.value = '0'
                else:
                    e.value = '%0.2f' % _f32({'+': x + y, '-': x - y, '*': x * y,
                                              '/': x / y if y else 0.0, '^': x if x > y else y}[s])
    elif e.parent is not None:
        v = get(s)
        if v is not None:
            e.value = v
    return True


def run(script, get, set_):
    """Execute a script. -> True when every line ran."""
    try:
        for _, toks in tokenize(script):
            if not evaluate(build([t for t, _ in toks]), get, set_):
                return False
    except ScriptError:
        return False
    return True


def assignments(script):
    """[(line_no, left-hand path)] of every assignment (also behind 'cond ?')."""
    out = []
    try:
        lines = tokenize(script)
    except ScriptError:
        return out
    for ln, toks in lines:
        try:
            stack = [build([t for t, _ in toks])]
        except ScriptError:
            continue
        while stack:
            e = stack.pop()
            if e is None:
                continue
            if e.value == '=' and e.lhs is not None and e.rhs is not None:
                out.append((ln, e.lhs.value))
            stack += [e.lhs, e.rhs]
    return out


def literals(script):
    """{path in lower case: text} of every 'path = value' whose right side is a single token."""
    out = {}
    try:
        for _, toks in tokenize(script):
            e = build([t for t, _ in toks])
            if e is not None and e.value == '=' and e.lhs is not None and e.rhs is not None and not (e.rhs.lhs or e.rhs.rhs):
                out[e.lhs.value.lower()] = e.rhs.value
    except ScriptError:
        pass
    return out


def lint(script):
    """Things that silently do something else than they look like. -> [(line_no, 'warning'|'note', text)]"""
    out = []
    try:
        lines = tokenize(script)
    except ScriptError as ex:
        why = ' (# starts a comment, inside quotes too)' if re.search(r"['\"][^'\"\n]*#", script) else ''
        return [(0, 'warning', f'{ex}{why}: the client runs none of this script')]
    for ln, text in enumerate(script.split('\n'), 1):
        if re.match(r'[^#]*=\s*#[0-9A-Fa-f]{6}\b', text):
            out.append((ln, 'warning', '# starts a comment, so no colour is assigned: copy it from a property of another widget'))
    for ln, toks in lines:
        vals = [t for t, _ in toks]
        for i, (t, q) in enumerate(toks):
            if q:
                continue
            prev = toks[i - 1] if i else None
            after_op = prev is None or (not prev[1] and prev[0] in PREC) or (not prev[1] and prev[0] in ('!', '('))
            nxt = vals[i + 1] if i + 1 < len(vals) else None
            if t == '/' and nxt is not None and (after_op or (prev[0] == '..' and not prev[1])):
                what = '../' + nxt if not after_op else '/' + nxt
                out.append((ln, 'warning', f"unquoted path '{what}': '/' is the division operator here. "
                                           f"Quote the path, or use a 'parent.' chain"))
            elif t == '-' and after_op and nxt is not None:
                out.append((ln, 'warning', f"unquoted negative number '-{nxt}' is read as a subtraction; quote it"))
            elif t in ('<', '>') and nxt == '=':
                out.append((ln, 'warning', f"'{t}=' is split into two operators; quote it ('{t}=') or turn the test round"))
            elif t == ')' and i + 1 < len(toks):
                out.append((ln, 'warning', 'everything after the first closing parenthesis is ignored'))
                break
            elif t == '(':
                out.append((ln, 'note', 'parentheses end the parsing of the line; one operator per statement is safer'))
            elif len(t) > 1 and re.search(r'[<>^]', t):
                out.append((ln, 'warning', f"'{t}' is one token: put spaces around < > ^"))
        ops = [t for t, q in toks if not q and t in ('-', '/')]
        if len(ops) > 1 and '(' not in vals:
            out.append((ln, 'note', 'operators of equal rank group from the right: a - b - c is a - (b - c)'))
    return out


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ('lint', 'eval'):
        sys.exit(__doc__)
    if sys.argv[1] == 'eval':
        for p, v in _trace(sys.argv[2]):
            print(f'{p} <- {v}')
        return
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from uiinc import UIFile, unescape_value
    bad = 0
    for n in UIFile.load(sys.argv[2]).iter():
        for a in n.attrs:
            if re.fullmatch(r'On[A-Za-z]+', a.name) and not a.name.lower().endswith('effector'):
                for ln, level, msg in lint(unescape_value(a.value)):
                    bad += level == 'warning'
                    print(f'{level.upper():8} {n.ui_path()}.{a.name} line {ln}: {msg}')
    print(f'{bad} warning(s)')


def _trace(script):
    vals, out = {}, []

    def set_(p, v):
        vals[p.lower()] = v
        out.append((p, v))
    run(script, lambda p: vals.get(p.lower()), set_)
    return out


if __name__ == '__main__':
    main()
