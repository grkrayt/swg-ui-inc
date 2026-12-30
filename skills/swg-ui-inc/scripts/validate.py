#!/usr/bin/env python3
"""
validate.py - check an edited SWG .inc against the original UI and the client code.

    validate.py --ui UI_DIR EDITED.inc [EDITED2.inc ...] [--json]

UI_DIR is the folder holding ui_root.ui and the ORIGINAL .inc files.  Each
EDITED file replaces the file of the same name (or use NAME=PATH to map an
edited file with a different name onto an original).  The tool loads the whole
UI twice, original and edited, like the client does (ui_root.ui + includes),
and reports:

  ERROR    something that worked in the original and is broken now:
           - a C++ CodeData lookup (from codedata_contracts.json) that resolved
             before and now fails or finds the wrong widget type (the public
             client FATALs on a required lookup failing)
           - a CodeData binding that resolved before and now dangles
           - an attribute value the loader cannot parse (bad colour, rect, ...)
           - a changed Ellipse the client cannot draw as written: Thickness over half the smaller Size,
             more than 2 decimals in a HUD, an arc that rounds to nothing, a new one without InnerRadiusColor,
             Opacity below 1 together with OpacityRelativeMin (the inner edge's alpha overflows)
           - the file no longer parses, or an edit touched bytes outside the
             changed elements (not detected here; use `uiinc.py roundtrip`)
  WARNING  probably unintended:
           - order changed among children whose ORDER the code uses
             (Reticles images, Ellipses included = reticle preference index; RadarTypes pages =
             radar preference index; LeadIndicators images)
           - new duplicate sibling names (lookups take the first match)
           - attribute name that looks like a typo of a known property
           - '/absolute.path' references that resolved before and now don't
           - Size outside MinimumSize/MaximumSize, rings that only touch, script lines that do something
             else than they look like (uiscript.py lint)
  NOTE     informational: public-code contracts that are ALREADY unmet in the
           original (the server's client differs from the public source there), etc.

Exit status: 1 if any ERROR, else 0.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uiinc import UITree, Node, UIFile, unescape_value  # noqa: E402
import uiscript  # noqa: E402

REF = os.path.join(os.path.dirname(HERE), 'references')

# ---------------------------------------------------------------- schema helpers


class Schema:
    def __init__(self):
        d = json.load(open(os.path.join(REF, 'ui_schema.json')))
        self.types = d['types']          # Tag -> {class, id, base}
        self.classes = d['classes']      # UIClass -> {id, base}
        self.props = d['properties']     # UIClass -> {PropName: T_type}
        self.id_to_class = {v['id']: c for c, v in self.classes.items() if v.get('id')}

    def class_of(self, tag: str):
        t = self.types.get(tag)
        return t['class'] if t else None

    def isa(self, tag: str, tui_id: str) -> bool:
        cls = self.class_of(tag)
        seen = set()
        while cls and cls not in seen:
            seen.add(cls)
            info = self.classes.get(cls, {})
            if info.get('id') == tui_id:
                return True
            if tui_id == 'TUIWidget' and cls == 'UIWidget':
                return True
            if tui_id == 'TUIBaseObject':
                return True
            cls = info.get('base')
        return False

    def known_props(self, tag: str) -> dict:
        out = {}
        cls = self.class_of(tag)
        seen = set()
        while cls and cls not in seen:
            seen.add(cls)
            out.update(self.props.get(cls, {}))
            cls = self.classes.get(cls, {}).get('base')
        # rectangle-style and palette properties every widget accepts
        if self.isa(tag, 'TUIWidget'):
            out.update(self.props.get('UIWidgetRectangleStyles', {}))
            out.update({'PalColor': 'T_string', 'PalBackgroundColor': 'T_string', 'PalBackgroundTint': 'T_string',
                        'PalTextColor': 'T_string', 'PalShade': 'T_float', 'Name': 'T_string'})
        out['Name'] = 'T_string'
        return out


INT = r'\s*-?\d+\s*'
FLT = r'\s*-?(\d+\.?\d*|\.\d+)'       # UIUtils::ParseFloat: no '+', no exponent, nothing after the number
VALID = {
    'T_color': re.compile(r'\s*#[0-9A-Fa-f]{6}\s*$'),
    'T_point': re.compile(rf'{INT},{INT}$'),
    'T_rect': re.compile(rf'{INT},{INT},{INT},{INT}$'),
    'T_int': re.compile(rf'{INT}$'),
    'T_float': re.compile(rf'{FLT}$'),
    'T_bool': re.compile(r'(true|false)$', re.I),      # UIUtils::ParseBoolean knows nothing else
}
# properties that are points/sizes but typed as string in the descriptors
FORCE = {'location': 'T_point', 'size': 'T_point', 'scrollextent': 'T_point', 'minimumsize': 'T_point',
         'maximumsize': 'T_point', 'minimumscrollextent': 'T_point', 'sourcerect': 'T_rect',
         'offset': 'T_point', 'offsetproportional': 'T_point',
         'visible': 'T_bool', 'enabled': 'T_bool', 'opacity': 'T_float', 'rotation': 'T_float',
         'color': 'T_color', 'backgroundcolor': 'T_color', 'backgroundtint': 'T_color', 'textcolor': 'T_color',
         'arcbegin': 'T_float', 'arcend': 'T_float', 'thickness': 'T_float', 'thicknessouter': 'T_float',
         'innerradiuscolor': 'T_color', 'innerradiusopacity': 'T_float', 'backgroundopacity': 'T_float',
         'opacityrelativemin': 'T_float'}

SIZE_TOKENS = {'f', 'a', 'h', 'p', 'fixed', 'absolute', 'halfabsolute', 'proportional'}
LOC_ALIASES = {'left', 'leftfixed', 'leftfixedleft', 'top', 'topfixed', 'topfixedtop', 'right', 'leftfixedright',
               'bottom', 'topfixedbottom', 'rightfixed', 'rightfixedright', 'bottomfixed', 'center',
               'leftfixedcenter', 'topfixedcenter', 'rightfixedcenter', 'bottomfixedcenter', 'proportional',
               'centerproportionalleft', 'centerproportionaltop', 'leftproportional', 'topproportional',
               'rightproportional', 'bottomproportional'}


def valid_pack_size(v: str) -> bool:
    for tok in v.split(','):
        t = tok.strip().lower()
        if t and t not in SIZE_TOKENS and not re.match(r'\d', t):
            return False
    return True


def valid_pack_loc(v: str) -> bool:
    for tok in v.split(','):
        t = tok.strip().lower()
        if not t or re.match(r'\d', t) or t in LOC_ALIASES:
            continue
        if re.fullmatch(r'[ncf][fp][ncf]', t):
            continue
        full = re.fullmatch(r'(near|center|far)(fixed|proportional)(near|center|far)', t)
        if full:
            continue
        return False
    return True


# ---------------------------------------------------------------- contract evaluation

def find_codedata(tree: UITree, page: Node):
    """CuiMediator: m_codeData = GET_UI_OBJ(page, UIData, "CodeData") (walks up parents)."""
    n = tree.resolve('CodeData', page)
    if n is not None and n.tag == 'Data':
        return n
    return None


def lookup(tree: UITree, page: Node, key: str):
    """Port of CuiMediator::getCodeDataObject. Returns (node, how)."""
    cd = find_codedata(tree, page)
    if cd is None:
        return None, 'no CodeData'
    val = cd.get(key)
    if val is not None:
        n = tree.resolve(unescape_value(val), page)
        return n, f"CodeData {key}='{val}'"
    n = page.get_child(key)
    return n, f'no CodeData key; fallback child lookup "{key}"'


def evaluate(tree: UITree, schema: Schema, contracts: dict, mmap: dict):
    """Returns list of records: (mediator_path, class, name, type, optional, status, detail, resolved_path)."""
    out = []

    def run(entry, page: Node, label: str):
        for cls in entry.get('classes', []):
            for c in contracts.get(cls, []):
                if c.get('dynamic'):
                    continue
                node, how = lookup(tree, page, c['name'])
                if node is None:
                    status = 'missing'
                elif not schema.isa(node.tag, c['type']):
                    status = 'wrong_type'
                else:
                    status = 'ok'
                out.append({'mediator': label, 'class': cls, 'name': c['name'], 'type': c['type'],
                            'optional': c['optional'], 'status': status, 'how': how,
                            'found': (node.tag + ' ' + tree.full_path(node)) if node is not None else None,
                            'src': f"{c['file']}:{c['line']}"})
        for key, sub in entry.get('children', {}).items():
            node, how = lookup(tree, page, key)
            if node is not None:
                run(sub, node, tree.full_path(node))
        co = entry.get('children_of')
        if co:
            holder, _ = lookup(tree, page, co['key'])
            if holder is not None:
                for ch in holder.named_children():
                    if ch.tag == 'Page':
                        classes = next((v for k, v in co['by_name'].items() if k.lower() == ch.name.lower()), None)
                        if classes:
                            run({'classes': classes}, ch, tree.full_path(ch))
    for _, entry in mmap.items():
        if not isinstance(entry, dict):
            continue
        page = tree.resolve(entry['page'])
        if page is not None:
            run(entry, page, entry['page'])
    return out


def codedata_bindings(tree: UITree, files: set):
    """All CodeData key->path bindings in the given files, with resolution."""
    res = {}
    for key, uf in tree.files.items():
        if uf is None or key not in files:
            continue
        for n in uf.iter():
            if n.tag == 'Data' and n.name == 'CodeData' and n.parent is not None:
                owner = n.parent
                op = tree.full_path(owner) if _attached(owner, tree) else owner.path()
                for a in n.attrs:
                    if a.name == 'Name':
                        continue
                    r = tree.resolve(unescape_value(a.value), owner)
                    res[(op, a.name.lower())] = (a.value, r.tag if r is not None else None,
                                                 tree.full_path(r) if r is not None else None)
    return res


def _attached(n: Node, tree: UITree) -> bool:
    while n.parent is not None:
        n = n.parent
    return n is tree.root


def abs_refs(tree: UITree, files: set):
    """'/absolute.path' attribute values (styles, palettes...) -> resolves?  Effector attributes are
    checked separately."""
    res = {}
    for key, uf in tree.files.items():
        if uf is None or key not in files:
            continue
        for n in uf.iter():
            for a in n.attrs:
                v = a.value
                an = a.name.lower()
                if an.endswith('effector') or an in ('runeffectorson', 'runeffectorsoff'):
                    continue
                if v.startswith('/') and len(v) > 1 and ' ' not in v and '\n' not in v:
                    r = tree.resolve(unescape_value(v))
                    where = tree.full_path(n) if _attached(n, tree) else n.path()
                    res[(where, a.name, v)] = r is not None
    return res


ORDER_SENSITIVE = [
    ('/HudSpace.ShipReticle', 'Reticles', 'TUIImage',      # an Ellipse is an Image too
     'SwgCuiShipReticle::enableReticle picks Reticles images BY INDEX = the reticle chosen in Options'),
    ('/HudSpace.radar', 'RadarTypes', 'TUIPage',
     'SwgCuiSpaceRadar::buildRadarPages: radar style chosen in Options is an INDEX into these pages'),
]


def order_snapshot(tree: UITree, schema: Schema, contracts_page_keys=ORDER_SENSITIVE):
    snap = {}
    for page_path, key, tui, why in contracts_page_keys:
        page = tree.resolve(page_path)
        if page is None:
            continue
        holder, _ = lookup(tree, page, key)
        if holder is None:
            continue
        names = [c.name for c in holder.named_children() if schema.isa(c.tag, tui)]
        snap[(page_path, key)] = (names, why)
    return snap


def dup_siblings(tree: UITree, files: set):
    res = set()
    for key, uf in tree.files.items():
        if uf is None or key not in files:
            continue
        for n in uf.iter():
            seen = {}
            for c in n.children:
                if c.tag in ('include',) or not c.name:
                    continue
                k = c.name.lower()
                if k in seen:
                    res.add((n.ui_path(), c.name))
                seen[k] = 1
    return res


def attr_problems(schema: Schema, uf: UIFile, only_nodes=None):
    errs, warns = [], []
    for n in uf.iter():
        if only_nodes is not None and (n.path(), n.tag) not in only_nodes:
            continue
        known = schema.known_props(n.tag) if schema.class_of(n.tag) else {}
        known_l = {k.lower(): t for k, t in known.items()}
        for a in n.attrs:
            ln = a.name.lower()
            t = FORCE.get(ln) or known_l.get(ln)
            v = unescape_value(a.value)
            if ln == 'packsize' and not valid_pack_size(v):
                errs.append(f"{n.ui_path()} ({n.tag}): PackSize='{v}' has an unknown token (use f,a,h,p or a number)")
            elif ln == 'packlocation' and not valid_pack_loc(v):
                errs.append(f"{n.ui_path()} ({n.tag}): PackLocation='{v}' has an unknown token (use nfn,cfc,fff,npn... per axis)")
            elif t in VALID and n.tag not in ('Data', 'DataSource', 'Namespace') and not VALID[t].match(v):
                if t == 'T_color' and re.fullmatch(r'\s*#[0-9A-Fa-f]{8}\s*', v):
                    errs.append(f"{n.ui_path()} ({n.tag}): {a.name}='{v}' - colours are #RRGGBB only; use Opacity for alpha")
                else:
                    errs.append(f"{n.ui_path()} ({n.tag}): {a.name}='{v}' is not a valid {t[2:]}")
            elif known and ln not in known_l and '.' not in a.name and not a.name[0].isdigit():
                close = difflib.get_close_matches(a.name, list(known.keys()), n=1, cutoff=0.85)
                if close and close[0].lower() != ln:
                    warns.append(f"{n.ui_path()} ({n.tag}): attribute '{a.name}' is unknown - did you mean '{close[0]}'? "
                                 f"(unknown names are stored silently and do nothing)")
    return errs, warns


def changed_nodes(orig: UIFile, edit: UIFile):
    """(path, tag) of elements whose opening tag text differs or that are new."""
    o = {}
    for n in orig.iter():
        o.setdefault((n.path(), n.tag), []).append(orig.text[n.start:n.open_end])
    ch = set()
    for n in edit.iter():
        k = (n.path(), n.tag)
        t = edit.text[n.start:n.open_end]
        if k not in o or t not in o[k]:
            ch.add(k)
    return ch


# ---------------------------------------------------------------- shared loaders / helpers

def load_contracts():
    """codedata_contracts.json + hand-expanded dynamic lookups (codedata_contracts_extra.json)."""
    c = json.load(open(os.path.join(REF, 'codedata_contracts.json')))
    xp = os.path.join(REF, 'codedata_contracts_extra.json')
    if os.path.exists(xp):
        for k, v in json.load(open(xp)).items():
            if k.startswith('_'):
                continue
            have = {r['name'].lower() for r in c.get(k, []) if not r.get('dynamic')}
            c.setdefault(k, []).extend(r for r in v if r['name'].lower() not in have)
    return c


def font_table(tree: UITree):
    """-> (faces {logical face: fixed face}, available {fixed face: [sizes]}) from TextStyleManager."""
    faces, avail = {}, {}
    tsm = None
    for uf in tree.files.values():
        if uf is None:
            continue
        for n in uf.iter():
            if n.tag == 'TextStyleManager':
                tsm = n
                break
        if tsm is not None:
            break
    if tsm is None:
        return faces, avail
    loc = (tsm.get('FontLocale') or 'en').lower()
    for a in tsm.attrs:
        m = re.fullmatch(rf'FontFaces_{loc}_(\w+)', a.name, re.I)
        if m:
            faces[m.group(1).lower()] = a.value.lower()
    fl = tsm.get(f'Fonts_{loc}') or ''
    for item in re.split(r'\.inc', fl):
        item = item.strip().split('/')[-1]
        m = re.fullmatch(r'(.+)_(\d+)', item)
        if m:
            avail.setdefault(m.group(1).lower(), []).append(int(m.group(2)))
    return faces, avail


def resolve_font(faces, avail, logical: str):
    """Port of UITextStyleManager::GetFontForLogicalFont. -> (fixed_face, size) or (None, None)."""
    if not logical:
        return None, None
    logical = logical.lower()
    if '_' not in logical:
        return None, None
    face, _, sz = logical.rpartition('_')
    try:
        size = int(sz)
    except ValueError:
        return None, None
    fixed = faces.get(face) or faces.get('default') or (next(iter(faces.values())) if faces else None)
    if fixed is None:
        return None, None
    sizes = set(avail.get(fixed, []))
    d = 1 if size < 14 else -1
    t = size
    while 11 <= t <= 120:
        if t in sizes:
            return fixed, t
        t += d
    return fixed, None


def font_by_path(tree: UITree, logical: str):
    """A Font that starts with '/' names a TextStyle directly; its size moves toward 14 like the others.
    -> (node, size) or (None, None)"""
    face, _, sz = (logical or '').rpartition('_')
    if not logical.startswith('/') or not sz.isdigit():
        return None, None
    size, d = int(sz), 1 if int(sz) < 14 else -1
    while 11 <= size <= 120:
        n = tree.resolve(f'{face}_{size}')
        if n is not None and n.tag == 'TextStyle':
            return n, size
        size += d
    return None, None


def keyed_pairs(ou: UIFile, eu: UIFile):
    """[(edited_node, original_node_or_None, {attr_lower: (old, new)})] for changed/added elements."""
    from uiinc import _keyed
    A, B = _keyed(ou), _keyed(eu)
    out = []
    for k, n in B.items():
        if n.tag == 'include':
            continue
        o = A.get(k)
        oa = {x.name.lower(): x.value for x in o.attrs} if o is not None else {}
        na = {x.name.lower(): x.value for x in n.attrs}
        ch = {an: (oa.get(an), na.get(an)) for an in set(oa) | set(na) if oa.get(an) != na.get(an)}
        if o is None or ch:
            out.append((n, o, ch))
    return out


SCRIPT_ATTR = re.compile(r'On[A-Za-z]+$', re.I)


def script_assignments(script: str):
    """lhs of every assignment in a UI script, as the client's parser sees it."""
    return [lhs for _, lhs in uiscript.assignments(script) if re.search(r'[A-Za-z]', lhs)]


def script_target_ok(tree: UITree, schema: 'Schema', ctx: Node, lhs: str):
    """Follow UIBaseObject/UIPage::SetProperty forwarding. -> (ok, why)."""
    if lhs.startswith('/'):
        ctx, lhs = tree.root, lhs[1:]
    while True:
        if lhs.startswith('../'):
            ctx, lhs = (ctx.parent if ctx.parent is not None else ctx), lhs[3:]
        elif lhs.lower().startswith('parent.'):
            p = ctx.parent
            while p is not None and p.tag == 'include':
                p = p.parent
            ctx, lhs = (p if p is not None else ctx), lhs[7:]
        else:
            break
    while '.' in lhs:
        if not schema.isa(ctx.tag, 'TUIPage'):
            return False, f"'{ctx.name}' is a {ctx.tag}, which does not forward '{lhs}' to children"
        head, _, rest = lhs.partition('.')
        nxt = next((c for c in ctx.named_children() if c.name.lower() == head.lower()), None)
        if nxt is None:
            return False, f"no direct child '{head}' under {tree.full_path(ctx) if ctx.parent is not None else ctx.name}"
        ctx, lhs = nxt, rest
    if ctx.tag == 'Ellipse' and lhs.lower() == 'percent':
        return False, 'an Ellipse has no Percent property, only code sets it. Change ArcBegin / ArcEnd instead'
    return True, ''


GAUGE_PROPERTIES = {'arcgauge': ('arcbegin', 'arcend'), 'arctick': ('arcbegin', 'arcend', 'visible'),
                    'arcgaugeoverdrive': ('arcbegin', 'arcend', 'visible'), 'text': ('text', 'localtext')}


def client_property(tree: UITree, ctx: Node, lhs: str):
    """The CodeData key if a script on ctx that assigns lhs writes a property CuiArcGuage reads or sets, else None."""
    *steps, prop = lhs.split('.')
    n = ctx
    for s in steps:
        n = n.parent if s.lower() == 'parent' else next((c for c in n.named_children() if c.name.lower() == s.lower()), None)
        while n is not None and n.tag == 'include':
            n = n.parent
        if n is None:
            return None
    page = n
    while page is not None:
        for data in page.named_children():
            if data.tag == 'Data' and data.name.lower() == 'codedata' and data.get('ArcGauge'):
                for key, props in GAUGE_PROPERTIES.items():
                    if prop.lower() in props and data.get(key) and tree.resolve(unescape_value(data.get(key)), page) is n:
                        return key
        page = page.parent
    return None


def palette_entries(tree: UITree, space: bool, name: str = 'Alpha_Blue'):
    folder = tree.resolve('/styles.space.palette' if space else '/styles.palette')
    if folder is None:
        return None
    pal = next((c for c in folder.named_children() if c.tag == 'Palette' and c.name.lower() == name.lower()), None)
    if pal is None:
        return None
    return {a.name.lower(): a.value for a in pal.attrs}


def in_space(tree: UITree, n: Node) -> bool:
    fp = tree.full_path(n).lower()
    return fp.startswith('/hudspace') or fp.startswith('/styles.space')


# ---------------------------------------------------------------- ellipses

HUD_PAGES = ('hudspace', 'groundhud')      # shown as copies, so an Ellipse's floats keep 2 decimals


def _ancestors(n):
    p = n.parent
    while p is not None:
        yield p
        p = p.parent


def _f(n, key, default=0.0):
    try:
        return float(n.get(key))
    except (TypeError, ValueError):
        return default


def _pt(n, key, default=(0, 0)):
    m = re.fullmatch(r'\s*(-?\d+)\s*,\s*(-?\d+)\s*', n.get(key) or '')
    return (int(m.group(1)), int(m.group(2))) if m else default


def ellipse_problems(n, o, ch, fp, runtime_arc):
    """Checks on one changed or added Ellipse. -> (errors, warnings)"""
    errs, warns = [], []
    hud = fp.lower().lstrip('/').split('.', 1)[0] in HUD_PAGES
    size, th = _pt(n, 'Size'), _f(n, 'Thickness', 1.0)
    if (o is None or {'thickness', 'size'} & set(ch)) and th > min(size) / 2 + 1e-6 and min(size) > 0:
        errs.append(f"{fp}: Thickness {th:g} is more than half the smaller Size ({min(size) / 2:g}). The client does not "
                    f"stop the inner radius at 0: the inner edge lands on the other side of the centre, so the shape "
                    f"folds over itself. Use at most {min(size) / 2:g}")
    for key in ('ArcBegin', 'ArcEnd', 'Thickness', 'ThicknessOuter', 'InnerRadiusOpacity'):
        v = n.get(key)
        if v is None or (o is not None and key.lower() not in ch) or not VALID['T_float'].match(v):
            continue
        if abs(float(v) - round(float(v), 2)) > 1e-9:
            (errs if hud else warns).append(
                f"{fp}: {key}='{v}' has more than 2 decimals; the HUD on screen is a copy made through text, which "
                f"rounds it to {float(v):.2f}. Write the value on the 0.01 grid and solve the shape for that")
    if not runtime_arc and (o is None or {'arcbegin', 'arcend'} & set(ch)):
        b, e = _f(n, 'ArcBegin', 0.0), _f(n, 'ArcEnd', 1.0)
        if (round(b, 2) == round(e, 2)) if hud else b == e:
            errs.append(f"{fp}: the arc {b:g} -> {e:g} is empty" + (' once it is rounded to 2 decimals' if b != e else '')
                        + ', nothing is drawn')
    if hud and not n.get('InnerRadiusColor') and _f(n, 'InnerRadiusOpacity', 1.0) > 0 and \
            (n.get('Color') or '#FFFFFF').strip().upper() != '#FFFFFF':
        msg = f"{fp}: no InnerRadiusColor: in a HUD the inner edge then turns white. Set it (usually = Color)"
        if o is None or 'innerradiuscolor' in ch:
            errs.append(msg)
        elif 'color' in ch:
            warns.append(msg)
    if o is None or {'opacity', 'opacityrelativemin', 'innerradiusopacity'} & set(ch):
        op, rel, inner = _f(n, 'Opacity', 1.0), _f(n, 'OpacityRelativeMin'), _f(n, 'InnerRadiusOpacity', 1.0)
        if op > 1 / 512 and (op * (1 - rel) + rel) / op * inner >= 256 / 255.5:
            why = f'Opacity {op:g} with OpacityRelativeMin {rel:g}' if rel > 0 else f'InnerRadiusOpacity {inner:g}'
            errs.append(f"{fp}: {why} pushes the inner edge's opacity above 1. The client stores it in one byte without a "
                        f"limit, so it wraps round to an arbitrary value. "
                        + ("Put OpacityRelativeMin on the page around it" if rel > 0 else 'Use at most 1.00'))
        elif op <= 1 / 512 and rel == 0 and n.get('InnerRadiusOpacity') and inner > 0:
            warns.append(f"{fp}: Opacity 0 hides the whole ellipse, the inner edge too (InnerRadiusOpacity {inner:g} has no "
                         f"effect). For a fade toward the outside use a small Opacity such as 0.02")
    if (o is None or 'size' in ch) and abs(size[0] - size[1]) == 1:
        warns.append(f"{fp}: Size {size[0]},{size[1]} is not round: the radii differ by half a unit. For a circle use equal "
                     f"sizes (shapes.md: a centre off the half-unit grid)")
    return errs, warns


def touching_rings(n, fp):
    """Sibling arcs round the same centre whose edges meet exactly but are cut into different segments."""
    out = []

    def geo(e):
        (x, y), (w, h) = _pt(e, 'Location'), _pt(e, 'Size')
        return (x + w / 2, y + h / 2), w / 2 - _f(e, 'ThicknessOuter'), w / 2 - _f(e, 'Thickness', 1.0), w == h, \
            sorted((_f(e, 'ArcBegin'), _f(e, 'ArcEnd', 1.0))), int(_f(e, 'CircleSegments', 48))
    c, ro, ri, circ, (a0, a1), seg = geo(n)
    for sib in (n.parent.children if n.parent is not None else []):
        if sib is n or sib.tag != 'Ellipse' or not circ:
            continue
        c2, ro2, ri2, circ2, (b0, b1), seg2 = geo(sib)
        if not circ2 or c != c2 or min(a1, b1) - max(a0, b0) <= 0.01:
            continue
        if (abs(ri - ro2) < 0.05 or abs(ro - ri2) < 0.05) and (seg != seg2 or a0 != b0):
            out.append(f"{fp}: only touches its sibling '{sib.name}' and is cut into other segments, so the background can "
                       f"show through as a thin line. Overlap them by 0.3-0.5 units, or give both the same "
                       f"CircleSegments and arc start")
    return out


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ui', required=True, help='folder with ui_root.ui and the original .inc files')
    ap.add_argument('edited', nargs='+', help='edited .inc files (NAME=PATH to map onto a different original name)')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--all-notes', action='store_true', help='list every pre-existing unmet contract')
    ap.add_argument('--tex', action='append', default=[],
                    help='texture folder(s): check that changed elements reference textures that exist and that '
                         'their SourceRect fits inside the texture')
    ap.add_argument('--strings', action='append', default=[],
                    help='string table folder(s) (string/en): check @table:key ids in changed elements')
    a = ap.parse_args()

    overrides = {}
    for e in a.edited:
        if '=' in e:
            name, path = e.split('=', 1)
        else:
            name, path = os.path.basename(e), e
        overrides[name.lower()] = os.path.abspath(path)
    files = set(overrides)

    schema = Schema()
    contracts = load_contracts()
    mmap = json.load(open(os.path.join(REF, 'mediator_map.json')))

    errors, warnings, notes = [], [], []

    # 1. parse edited files on their own
    for name, path in overrides.items():
        try:
            UIFile.load(path)
        except Exception as ex:  # noqa: BLE001
            errors.append(f'{name}: does not parse: {ex}')
    if errors:
        _report(errors, warnings, notes, a.json)
        sys.exit(1)

    orig = UITree.load_root(a.ui)
    edit = UITree.load_root(a.ui, overrides=overrides)
    in_folder = {f.lower() for f in os.listdir(a.ui)}
    for name in files:
        if orig.files.get(name) is None:
            if edit.files.get(name) is not None:
                notes.append(f'{name}: new file, there is no original to compare it with; checked standalone only')
            elif name in in_folder:
                warnings.append(f'{name}: not included from ui_root.ui, so it was only checked on its own, not against the '
                                f'original or the client code')
            else:
                errors.append(f'{name}: no file of this name in --ui, so it was not compared with anything. If it is an '
                              f'edited copy under another name, pass ORIGINAL_NAME.inc={overrides[name]}')

    # 2. C++ contracts
    ev_o = {(r['mediator'], r['class'], r['name']): r for r in evaluate(orig, schema, contracts, mmap)}
    ev_e = {(r['mediator'], r['class'], r['name']): r for r in evaluate(edit, schema, contracts, mmap)}
    pre_unmet = 0
    for k, re_ in ev_e.items():
        ro = ev_o.get(k)
        sev = 'required' if not re_['optional'] else 'optional'
        if re_['status'] != 'ok':
            if ro is None or ro['status'] == 'ok':
                msg = (f"{re_['mediator']}: {re_['class']} looks up {re_['type'][3:]} '{re_['name']}' ({sev}, "
                       f"{re_['src']}) -> {re_['status']} ({re_['how']}; found {re_['found']}). "
                       f"It resolved in the original ({ro['found'] if ro else 'n/a'}).")
                (errors if not re_['optional'] else warnings).append(msg)
            else:
                pre_unmet += 1
                if a.all_notes:
                    notes.append(f"already unmet in original: {re_['mediator']} {re_['class']} '{re_['name']}' "
                                 f"({re_['status']}, {sev})")
        elif ro is not None and ro['status'] == 'ok' and ro['found'] != re_['found']:
            warnings.append(f"{re_['mediator']}: {re_['class']} lookup '{re_['name']}' now finds {re_['found']} "
                            f"(was {ro['found']}). A renamed/added/moved element changed which widget the code drives "
                            f"(lookups take the first match).")
    for k, ro in ev_o.items():
        if k not in ev_e and ro['status'] == 'ok':
            errors.append(f"{ro['mediator']}: page for {ro['class']} no longer found, so its lookups cannot run "
                          f"(was ok for '{ro['name']}')")
    if pre_unmet and not a.all_notes:
        notes.append(f'{pre_unmet} public-client CodeData lookups are already unmet in the ORIGINAL files - '
                     f"the server's client differs from the public source there (use --all-notes to list)")

    # 3. CodeData bindings in edited files
    bo, be = codedata_bindings(orig, files), codedata_bindings(edit, files)
    for k, (val, tag, fp) in be.items():
        o = bo.get(k)
        if tag is None and (o is None or o[1] is not None):
            (warnings if o is None else errors).append(
                f"CodeData on {k[0]}: {k[1]}='{val}' does not resolve" + (" (it did in the original)" if o else ' (new binding)'))
        elif o is not None and o[1] is not None and tag is not None and o[1] != tag:
            errors.append(f"CodeData on {k[0]}: {k[1]} now points at a {tag} (was {o[1]})")
    for k, o in bo.items():
        if k not in be and o[1] is not None:
            warnings.append(f"CodeData on {k[0]}: binding {k[1]}='{o[0]}' was removed (or its owner page renamed)")

    # 4. absolute references
    ro_, re2 = abs_refs(orig, files), abs_refs(edit, files)
    for k, ok in re2.items():
        if not ok and ro_.get(k, False):
            warnings.append(f"{k[0]}: {k[1]}='{k[2]}' no longer resolves")
        elif not ok and k not in ro_:
            warnings.append(f"{k[0]}: {k[1]}='{k[2]}' does not resolve (new reference)")

    # 5. order-sensitive children
    so, se = order_snapshot(orig, schema), order_snapshot(edit, schema)
    for k, (names, why) in so.items():
        if k not in se or se[k][0] == names:
            continue
        if se[k][0][:len(names)] == names:
            notes.append(f"{k[1]} under {k[0]}: added at the end: {se[k][0][len(names):]}. Existing choices keep their number")
        else:
            warnings.append(f"order of {k[1]} children under {k[0]} changed: {names} -> {se[k][0]}. {why}. The player's "
                            f"saved number stays, so another one can be selected: tell them the new number")

    # 6. duplicates
    do, de = dup_siblings(orig, files), dup_siblings(edit, files)
    for d in sorted(de - do):
        warnings.append(f'{d[0]}: two children named {d[1]!r} - path lookups take the FIRST one in file order')

    # 7. attribute syntax on changed elements
    for name in files:
        eu, ou = edit.files.get(name), orig.files.get(name)
        if eu is None:
            eu = UIFile.load(overrides[name])
        only = changed_nodes(ou, eu) if ou is not None else None
        e2, w2 = attr_problems(schema, eu, only)
        errors += [f'{name}: {x}' for x in e2]
        warnings += [f'{name}: {x}' for x in w2]
        if only is not None:
            notes.append(f'{name}: {len(only)} element(s) changed or added')

    # 8. deeper checks on changed / added elements
    overrides_tbl = {k: v for k, v in json.load(open(os.path.join(REF, 'runtime_overrides.json'))).items()
                     if not k.startswith('_')}
    driven = {}   # full path -> [(class:name, entry, 'self'|'child')]
    for r in ev_e.values():
        if r['status'] != 'ok':
            continue
        key = f"{r['class']}:{r['name']}"
        ent = overrides_tbl.get(key)
        if ent:
            driven.setdefault(r['found'].split(' ', 1)[1], []).append((key, ent))
    faces, avail = font_table(edit)
    pal_space, pal_ground = palette_entries(edit, True), palette_entries(edit, False)
    tex_sizes = {}

    def tex_size(name):
        k = name.lower()
        if k not in tex_sizes:
            tex_sizes[k] = None
            for d in a.tex:
                for ext in ('.dds', '.png', '.tga'):
                    pth = os.path.join(d, name + ext)
                    if not os.path.exists(pth):
                        cands = [f for f in os.listdir(d) if f.lower() == (name + ext).lower()] if os.path.isdir(d) else []
                        pth = os.path.join(d, cands[0]) if cands else None
                    if pth and os.path.exists(pth):
                        try:
                            if pth.lower().endswith('.dds'):
                                hb = open(pth, 'rb').read(20)
                                tex_sizes[k] = (int.from_bytes(hb[16:20], 'little'), int.from_bytes(hb[12:16], 'little'))
                            else:
                                from PIL import Image as _I
                                tex_sizes[k] = _I.open(pth).size
                        except OSError:
                            pass
                        break
                if tex_sizes[k]:
                    break
        return tex_sizes[k]
    stf = None
    if a.strings:
        from stf import StringTables
        stf = StringTables(a.strings)
    for name in files:
        eu, ou = edit.files.get(name), orig.files.get(name)
        if eu is None or ou is None:
            continue
        for n, o, ch in keyed_pairs(ou, eu):
            fp = edit.full_path(n)
            # 8a runtime-overwritten properties
            hits = [(k, e, 'props') for k, e in driven.get(fp, [])]
            par = edit.full_path(n.parent) if n.parent is not None and n.parent.tag != 'include' else None
            if n.parent is not None and n.parent.tag == 'include' and n.parent.parent is not None:
                par = edit.full_path(n.parent.parent)
            hits += [(k, e, 'children_props') for k, e in driven.get(par, [])] if par else []
            for k, e, which in hits:
                props = {p.lower() for p in e.get(which, [])}
                touched = sorted(a for a in ch if a in props)
                if 'size' in touched and n.get('Size') and n.get('Size') == n.get('MinimumSize') == n.get('MaximumSize'):
                    touched.remove('size')      # a saved window size is clamped to this one, so the edit does show
                if touched:
                    warnings.append(f"{fp}: you changed {', '.join(touched)}, but {k} overwrites "
                                    f"{'it' if which == 'props' else 'that on its children'} at runtime - "
                                    f"no visible effect. {e['why']}")
            # 8b clipping (authored geometry vs parent)
            if schema.isa(n.tag, 'TUIWidget') and any(a in ch for a in ('location', 'size')) or (o is None and schema.isa(n.tag, 'TUIWidget')):
                def overflow(node):
                    p = node.parent
                    while p is not None and p.tag == 'include':
                        p = p.parent
                    if p is None or not schema.isa(p.tag, 'TUIWidget'):
                        return 0
                    from render import ints as _ints
                    ps = _ints(p.get('Size'), 2)
                    loc = _ints(node.get('Location'), 2) or [0, 0]
                    sz = _ints(node.get('Size'), 2) or [0, 0]
                    if not ps:
                        return 0
                    return max(0, -loc[0]) + max(0, -loc[1]) + max(0, loc[0] + sz[0] - ps[0]) + max(0, loc[1] + sz[1] - ps[1])
                def outside(node):
                    """No common area with the parent: UICanvas::Clip then skips the widget and its children."""
                    p = node.parent
                    while p is not None and p.tag == 'include':
                        p = p.parent
                    if p is None or not schema.isa(p.tag, 'TUIWidget') or not p.get('Size') or not node.get('Size'):
                        return False
                    (x, y), (w, h), (pw, ph) = _pt(node, 'Location'), _pt(node, 'Size'), _pt(p, 'Size')
                    return w > 0 and h > 0 and (x + w <= 0 or y + h <= 0 or x >= pw or y >= ph)
                gone = outside(n) and not (o is not None and outside(o))
                if gone:
                    warnings.append(f"{fp}: its rectangle has no common area with its parent, so the client skips it"
                                    + (". Ellipses are not cut at the page, but this rule holds for them too: let the "
                                       "rectangle reach at least one unit inside" if n.tag == 'Ellipse' else ''))
                ov_e = 0 if gone else overflow(n)
                ov_o = overflow(o) if o is not None else 0
                if ov_e > ov_o and ov_e > 0:
                    turned = any(_f(p, 'Rotation') for p in _ancestors(n))
                    if n.tag == 'Ellipse' or turned:
                        notes.append(f"{fp}: now sticks out of its parent by {ov_e} UI units in total. "
                                     f"{'Ellipses are' if n.tag == 'Ellipse' else 'Pictures in a rotated page are'} not cut "
                                     f"there, but it disappears if its rectangle leaves the parent completely")
                    else:
                        warnings.append(f"{fp}: now sticks out of its parent by {ov_e} UI units in total - pictures, text "
                                        f"and backgrounds are cut at the parent's rectangle, so that part is lost "
                                        f"(enlarge the parent, or move it inside)")
            # 8b2 Size against MinimumSize / MaximumSize
            if schema.isa(n.tag, 'TUIWidget') and (o is None or {'size', 'minimumsize', 'maximumsize'} & set(ch)) and n.get('Size'):
                sz, mn, mx = _pt(n, 'Size'), _pt(n, 'MinimumSize'), _pt(n, 'MaximumSize', (16384, 16384))
                for lim, bad in (('MaximumSize', any(sz[i] > mx[i] for i in (0, 1))),
                                 ('MinimumSize', any(sz[i] < mn[i] for i in (0, 1)))):
                    if bad:
                        warnings.append(f"{fp}: Size {sz[0]},{sz[1]} is {'above' if lim == 'MaximumSize' else 'below'} its {lim} "
                                        f"{n.get(lim)}: the client clamps it")
            # 8b3 ellipses
            if n.tag == 'Ellipse':
                runtime_arc = any('ArcBegin' in e.get('props', []) for _, e in driven.get(fp, []))
                e3, w3 = ellipse_problems(n, o, ch, fp, runtime_arc)
                errors += e3
                warnings += w3
                if o is None or {'size', 'location', 'thickness', 'thicknessouter', 'circlesegments', 'arcbegin', 'arcend'} & set(ch):
                    warnings += [w for w in touching_rings(n, fp) if not runtime_arc]
            # 8c scripts
            for at in n.attrs:
                if SCRIPT_ATTR.fullmatch(at.name) and not at.name.lower().endswith('effector') and '=' in at.value:
                    if at.name.lower() not in ch and o is not None:
                        continue
                    for ln_, level, msg in uiscript.lint(unescape_value(at.value)):
                        (warnings if level == 'warning' else notes).append(f"{fp}: {at.name} script line {ln_}: {msg}")
                    lit = uiscript.literals(unescape_value(at.value))
                    mx = _pt(n, 'MaximumSize', (16384, 16384))
                    for axis, key in enumerate(('sizex', 'sizey')):
                        m = re.fullmatch(r'\d+', lit.get(key, ''))
                        if m and int(m.group()) > mx[axis]:
                            warnings.append(f"{fp}: {at.name} script sets {key} to {m.group()}, above its MaximumSize "
                                            f"({mx[axis]}{'' if n.get('MaximumSize') else ', the default'}): the client clamps it")
                    if at.name.lower() == 'onsizechanged' and re.search(r'(^|[,\s])[0-9.]+([,\s]|$)', n.get('PackSize') or '') and \
                            any(p.lower() == 'parent.pack' for _, p in uiscript.assignments(unescape_value(at.value))):
                        warnings.append(f"{fp}: OnSizeChanged packs the parent itself. As a script for every drawn frame this stops "
                                        f"after a while; hide and show a small page instead (format.md 8e)")
                    if at.name.lower() == 'onsizechanged' and re.search(r'(^|[,\s])[0-9.]+([,\s]|$)', n.get('PackSize') or ''):
                        for lhs in uiscript.assignments(unescape_value(at.value)):
                            hit = client_property(edit, n, lhs[1])
                            if hit:
                                warnings.append(f"{fp}: this script runs again and again and sets {lhs[1]}, which the client reads or "
                                                f"sets itself (CodeData {hit}). With a mouse cursor on screen it also runs after the drawing, "
                                                f"and the client finds the script's value. Hide the element and draw your own instead (format.md 8e)")
                    if at.name.lower() == 'onshow' and (n.get('Visible') or 'true').lower() != 'false':
                        notes.append(f"{fp}: OnShow runs when the widget goes from hidden to visible, and it is visible in the "
                                     f"file. Set Visible='false' if code shows it, unless code hides it first (reticles, the "
                                     f"radar's station icons)")
                    for lhs in script_assignments(unescape_value(at.value)):
                        ok, why = script_target_ok(edit, schema, n, lhs)
                        if not ok:
                            warnings.append(f"{fp}: {at.name} script '{lhs}=...' does nothing: {why} "
                                            f"(the assignment is silently stored as a custom property)")
            # 8d effector references
            for at in n.attrs:
                an = at.name.lower()
                if (an.endswith('effector') and an.startswith('on')) or an in ('runeffectorson', 'runeffectorsoff'):
                    if an not in ch and o is not None:
                        continue
                    tgt = edit.resolve(unescape_value(at.value), n) if at.value else None
                    if tgt is None or not schema.isa(tgt.tag, 'TUIEffector'):
                        warnings.append(f"{fp}: {at.name}='{at.value}' does not resolve to an effector "
                                        f"({'not found' if tgt is None else 'found a ' + tgt.tag})")
            # 8e palette entries
            pal = pal_space if in_space(edit, n) else pal_ground
            for at in n.attrs:
                an = at.name.lower()
                if an.startswith('pal') and an != 'palshade' and (an in ch or o is None) and pal is not None:
                    if at.value.lower() not in pal:
                        warnings.append(f"{fp}: {at.name}='{at.value}' is not an entry of the "
                                        f"{'space' if in_space(edit, n) else 'ground'} palette Alpha_Blue - the "
                                        f"palette will not recolour it (other palettes may differ)")
            # 8f fonts
            for at in n.attrs:
                an = at.name.lower()
                if (an == 'font' or an.endswith('textstyle')) and (an in ch or o is None) and at.value.startswith('/'):
                    ts, _ = font_by_path(edit, at.value)
                    if ts is None:
                        warnings.append(f"{fp}: {at.name}='{at.value}' does not resolve to a TextStyle; the client uses "
                                        f"the default font (the style's name must end in _<size>)")
                    elif edit.full_path(ts).lower().lstrip('/').split('.', 1)[0] in HUD_PAGES:
                        warnings.append(f"{fp}: {at.name}='{at.value}' points into a HUD page. While the HUD is copied that "
                                        f"path does not exist and the default font can stick. Move the TextStyle outside "
                                        f"it, e.g. to ui_styles.inc")
                elif (an == 'font' or an.endswith('textstyle')) and (an in ch or o is None) and faces:
                    fixed, size = resolve_font(faces, avail, at.value)
                    face = at.value.lower().rpartition('_')[0]
                    if fixed is None or size is None:
                        warnings.append(f"{fp}: {at.name}='{at.value}' matches no font file")
                    elif face not in faces:
                        warnings.append(f"{fp}: {at.name}='{at.value}': face '{face}' is unknown, the client uses "
                                        f"'default' ({fixed}_{size}) instead. Faces: {', '.join(sorted(faces))}")
                    elif str(size) != at.value.rpartition('_')[2]:
                        notes.append(f"{fp}: {at.name}='{at.value}' has no exact font file; the client uses "
                                     f"{fixed}_{size} (sizes for {fixed}: {sorted(avail.get(fixed, []))})")

            # 8g textures and SourceRect bounds
            src_at = next((x for x in ('SourceResource', 'Source', 'SourceFile') if n.get(x)), None)
            if src_at and a.tex and (o is None or any(x in ch for x in (src_at.lower(), 'sourcerect'))):
                from render import split_resource as _split, ints as _ints
                _, tname = _split(unescape_value(n.get(src_at)))
                if tname:
                    ts = tex_size(tname)
                    if ts is None:
                        warnings.append(f"{fp}: texture '{tname}' is not in the --tex folder(s) - fine if the "
                                        f"client has it in a TRE, otherwise the element draws nothing")
                    elif n.tag != 'Ellipse':
                        r = _ints(n.get('SourceRect'), 4)
                        if r:
                            xa, xb, ya, yb = min(r[0], r[2]), max(r[0], r[2]), min(r[1], r[3]), max(r[1], r[3])
                            if xa == xb or ya == yb:
                                warnings.append(f"{fp}: SourceRect='{n.get('SourceRect')}' is empty")
                            elif xa < 0 or ya < 0 or xb > ts[0] or yb > ts[1]:
                                warnings.append(f"{fp}: SourceRect='{n.get('SourceRect')}' goes outside {tname} "
                                                f"({ts[0]}x{ts[1]}) - the out-of-range part samples clamped/garbage texels")
            if n.tag == 'Ellipse' and _f(n, 'LineSegments') >= 1 and (o is None or 'sourceresource' in ch or 'linesegments' in ch) and n.get('SourceResource'):
                notes.append(f"{fp}: LineSegments={n.get('LineSegments')} draws 1-px outline lines - its "
                             f"SourceResource texture is ignored (remove LineSegments for a textured band)")
            # 8h string ids
            if stf is not None:
                for at in n.attrs:
                    an = at.name.lower()
                    if an not in ('text', 'localtext', 'tooltip', 'localtooltip') or (an not in ch and o is not None):
                        continue
                    for tbl, key in re.findall(r'@([A-Za-z0-9_/]+):([A-Za-z0-9_]+)', unescape_value(at.value)):
                        if stf.lookup(tbl, key) is None:
                            warnings.append(f"{fp}: {at.name} refers to @{tbl}:{key}, which is not in the "
                                            f"--strings tables - the client shows the raw id")

    _report(errors, warnings, notes, a.json)
    sys.exit(1 if errors else 0)


def _report(errors, warnings, notes, as_json):
    if as_json:
        print(json.dumps({'errors': errors, 'warnings': warnings, 'notes': notes}, indent=1))
        return
    for e in errors:
        print('ERROR   ', e)
    for w in warnings:
        print('WARNING ', w)
    for n in notes:
        print('NOTE    ', n)
    print(f'\n{len(errors)} error(s), {len(warnings)} warning(s)')


if __name__ == '__main__':
    main()
