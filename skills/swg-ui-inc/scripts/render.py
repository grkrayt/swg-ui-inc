#!/usr/bin/env python3
"""
render.py - preview SWG UI (.inc) the way the client lays it out and draws it.

    render.py --ui UI_DIR --tex TEX_DIR [--tex DIR2] [--edited NAME=PATH ...]
              [--scenario scenario.json] [--target /HudSpace.radar] [--palette NAME]
              [--strings STRING_DIR/en] [--screen 1920x1080] [--scale 1.0]
              [--bg screenshot.png|#RRGGBB|checker] [--compare shot.png --compare-mode blend|split|side|diff]
              [--crop auto|x,y,w,h] [--zoom 2] [--outline] [--rects rects.json]
              [--animate SECONDS --fps N]  -o out.png|out.gif

What it reproduces (from the public client source, see references/format.md):
  * packing (PackLocation/PackSize) against the real screen size, Min/MaximumSize
  * render order: children are drawn in REVERSE file order (first child = on top)
  * clipping: pictures, text and backgrounds are cut at the rectangles of their ancestors, unless something
    in the chain is rotated; Ellipses are never cut; a widget whose rectangle misses the clip is skipped
  * Rotation (turns, clockwise, about the widget centre), Color multiplied down the
    tree, Opacity with OpacityRelativeMin, BackgroundOpacity + RStyleDefault 9-slice
  * palettes (PalColor/PalBgColor/PalTextColor..., space palettes), runtime overrides
  * Image: SourceResource 'shader:texture' + SourceRect (reversed rect = mirrored),
    Style -> ImageStyle (Source/SourceRect), animated ImageStyles (ImageFrame, Playtime,
    Loop, Reversing on the global UI clock), additive blending for ui_shader_add
  * Ellipse: exact port of UIEllipse::Render (ArcBegin/ArcEnd in turns from 3 o'clock
    clockwise, Thickness/ThicknessOuter, Percent fill direction, inner/outer vertex
    colours, whole-texture-per-segment UVs, texture colour x vertex colour) and LineSegments
    outline mode (1-px lines).
    Radii are not clamped, and inside a HUD the ellipse's floats are rounded to 2 decimals
    and a missing InnerRadiusColor is white, because the client shows a copy of the HUD page
  * Text: bitmap fonts from <ui>/font/*.inc (DejaVu fallback), inline colour codes,
    word wrap like UITextStyle (breaks at ' ' '-' ',' ';'), MaxLines, '...' truncation,
    drop shadow rules, string ids from real .stf tables (--strings)
  * Button styles, Composite and VolumePage layout
  * Effectors stepped at 60 Hz: Color, Opacity, Rotation, Location, Size; deformers:
    DeformerRotate (window open/close, affine, its clock runs 1.8x) and DeformerWave
    (approximated per widget)
  * Runtime behaviour from the scenario (see references/space_hud.md): ship reticle,
    arc gauges (CuiArcGauge), radar type selection, shield/armor arcs, spherical radar
    blips (BlipPane) and planar radar blips (head + height line), target and damage
    arrows, missile-lock warning, explicit Visible/Percent/Rotation/Text/property overrides.
  * OnShow / OnHide / OnSizeChanged scripts (port of UIScriptEngine, uiscript.py) for widgets the
    scenario shows, hides or resizes, in the client's order: every page is packed (its size scripts
    run), the HUD is copied with 2 decimals, code shows its widgets, and scripts that packing starts
    again run before every drawing. A shape that loses its fine angles in the copy is reported

Not reproduced: Pie (ground toolbar cooldowns), 3D viewers, particle/video widgets, the client's
bookkeeping of which page needs packing (here every drawing packs, so a script chain that would stop
in game goes on; validate.py warns about the usual cause), the second run of such scripts while a
mouse cursor is on screen (format.md 8e, "It also runs at other moments"),
per-vertex DeformerWave detail, and anything a server's modified client does that the
public source does not (compare with an in-game screenshot).
Missing textures are drawn as hatched placeholders and listed in the report.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

import numpy as np
from PIL import Image

try:
    import cairocffi as cairo
except ImportError:  # pragma: no cover
    sys.exit('needs cairocffi: pip install cairocffi (and libcairo2)')



HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uiinc import UITree, Node, unescape_value  # noqa: E402
from validate import Schema, lookup, font_table, font_by_path, resolve_font  # noqa: E402
from stf import StringTables  # noqa: E402
import uiscript  # noqa: E402

# ---------------------------------------------------------------- parsing helpers


def flts(v, n=None):
    if v is None:
        return None
    try:
        out = [float(x) for x in re.split(r'[,\s]+', str(v).strip()) if x != '']
    except ValueError:
        return None
    return out if (n is None or len(out) == n) else None


def ints(v, n=None):
    if v is None:
        return None
    try:
        out = [int(round(float(x))) for x in v.split(',')]
    except ValueError:
        return None
    return out if n is None or len(out) >= n else None


def flt(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def color(v, d=(1.0, 1.0, 1.0)):
    if not v:
        return d
    m = re.fullmatch(r'\s*#([0-9A-Fa-f]{6})\s*', v)
    if not m:
        return d
    h = m.group(1)
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def boolv(v, d=True):
    """UIUtils::ParseBoolean: only 'true' and 'false' parse; anything else leaves the default."""
    return {'true': True, 'false': False}.get((v or '').lower(), d)


def trunc_div(a, b):
    """C++ integer division (toward zero)."""
    q = abs(int(a)) // abs(int(b))
    return q if (a < 0) == (b < 0) else -q


def round2(v):
    """'%0.2f' text round trip, as UIBaseObject::CopyPropertiesFrom does."""
    return float('%0.2f' % v)


# ---------------------------------------------------------------- packing (port of UIPacking)

LOC_ALIAS = {}
for names, code in [(['left', 'leftfixed', 'leftfixedleft', 'top', 'topfixed', 'topfixedtop'], 'nfn'),
                    (['right', 'leftfixedright', 'bottom', 'topfixedbottom'], 'nff'),
                    (['rightfixed', 'rightfixedright', 'bottomfixed'], 'fff'),
                    (['center', 'leftfixedcenter', 'topfixedcenter'], 'nfc'),
                    (['rightfixedcenter', 'bottomfixedcenter'], 'ffc'),
                    (['proportional', 'centerproportionalleft', 'centerproportionaltop'], 'cpn'),
                    (['leftproportional', 'topproportional'], 'npn'),
                    (['rightproportional', 'bottomproportional'], 'fpf')]:
    for n_ in names:
        LOC_ALIAS[n_] = code
REG = {'n': 0, 'c': 1, 'f': 2, 'near': 0, 'center': 1, 'far': 2}


def parse_loc_token(t):
    t = t.strip().lower()
    if not t:
        return None
    if t in LOC_ALIAS:
        t = LOC_ALIAS[t]
    m = re.fullmatch(r'(near|center|far)(fixed|proportional)(near|center|far)', t)
    if m:
        return (REG[m.group(1)], m.group(2)[0], REG[m.group(3)])
    if re.fullmatch(r'[ncf][fp][ncf]', t):
        return (REG[t[0]], t[1], REG[t[2]])
    return None


def parse_size_token(t):
    t = t.strip().lower()
    if not t:
        return None
    if t in ('f', 'fixed'):
        return ('f', None)
    if t in ('a', 'absolute'):
        return ('a', None)
    if t in ('h', 'halfabsolute'):
        return ('h', None)
    if t in ('p', 'proportional'):
        return ('p', None)
    if re.match(r'\d', t):
        return ('u', float(re.match(r'[\d.]+', t).group(0)))
    return None


def axis_tokens(v):
    if not v:
        return [None, None]
    parts = v.split(',')
    return [parts[0] if parts else None, parts[1] if len(parts) > 1 else None]


def pack_size(tok, w0, p0, p1):
    if tok is None:
        return w0
    k, u = tok
    if k == 'f':
        return w0
    if k == 'a':
        return p1 - (p0 - w0)
    if k == 'h':
        return p1 // 2 - (p0 // 2 - w0)
    if k == 'p':
        return int(w0 * p1 / p0) if p0 else int(p1 / 2)
    if k == 'u':
        return int(p1 * u)
    return w0


def _point(region, near, far):
    return near if region == 0 else (near + far) // 2 if region == 1 else far


def pack_loc(tok, l0, w0, p0, l_size_new, p1):
    """tok=(widgetRegion, 'f'|'p', parentRegion). Authored: l0,w0 in parent p0. New size, new parent."""
    if tok is None:
        return l0
    wr, kind, pr = tok
    wp0 = _point(wr, l0, l0 + w0)
    pp0 = _point(pr, 0, p0)
    d0 = wp0 - pp0
    # the size may already have changed: performPacking uses current (new) size
    wp1_rel = _point(wr, 0, l_size_new)          # widget point offset from its near edge
    pp1 = _point(pr, 0, p1)
    if kind == 'f':
        dist = d0
    else:
        dist = int(d0 * p1 / p0) if p0 else d0
    return pp1 + dist - wp1_rel


# ---------------------------------------------------------------- textures

class Textures:
    def __init__(self, dirs):
        self.index = {}
        for d in dirs:
            for root, _, files in os.walk(d):
                for f in files:
                    b, ext = os.path.splitext(f)
                    if ext.lower() in ('.dds', '.png', '.tga'):
                        self.index.setdefault(b.lower(), os.path.join(root, f))
        self.cache = {}
        self.missing = set()
        self.used = set()

    def get(self, name):
        if not name:
            return None
        key = name.lower()
        if key in self.cache:
            return self.cache[key]
        p = self.index.get(key)
        arr = None
        if p:
            try:
                im = Image.open(p).convert('RGBA')
                arr = np.asarray(im, dtype=np.float32) / 255.0
                self.used.add(name)
            except Exception:  # noqa: BLE001
                arr = None
        if arr is None:
            self.missing.add(name)
        self.cache[key] = arr
        return arr


def split_resource(res):
    """'ui_shader_add:ui_space_hud' -> ('ui_shader_add', 'ui_space_hud')."""
    if not res:
        return None, None
    if ':' in res:
        s, t = res.split(':', 1)
        return s, t
    return '', res


def is_additive(shader):
    return bool(shader) and 'add' in shader.lower()


# ---------------------------------------------------------------- renderer

# UIPaletteRegistrySetup: (type id, palette property, colour property it overwrites)
PAL_MAP = [
    ('TUIWidget', 'PalColor', 'Color'), ('TUIWidget', 'PalBgColor', 'BackgroundColor'),
    ('TUIWidget', 'PalBgTint', 'BackgroundTint'), ('TUIText', 'PalText', 'TextColor'),
    ('TUICheckbox', 'PalText', 'TextColor'), ('TUIPie', 'PalPie', 'PieColor'),
    ('TUIRectangleStyle', 'PalColor', 'Color'),
    ('TUIButtonStyle', 'PalNormalText', 'NormalTextColor'), ('TUIButtonStyle', 'PalNormalIcon', 'NormalIconColor'),
    ('TUIButtonStyle', 'PalHoverText', 'MouseOverTextColor'), ('TUIButtonStyle', 'PalHoverIcon', 'MouseOverIconColor'),
    ('TUIButtonStyle', 'PalActivatedText', 'PressedTextColor'), ('TUIButtonStyle', 'PalActivatedIcon', 'PressedIconColor'),
    ('TUIButtonStyle', 'PalSelectedText', 'SelectedTextColor'), ('TUIButtonStyle', 'PalSelectedIcon', 'SelectedIconColor'),
    ('TUIButtonStyle', 'PalDisabledText', 'DisabledTextColor'), ('TUIButtonStyle', 'PalDisabledIcon', 'DisabledIconColor'),
    ('TUIColorEffector', 'PalTarget', 'TargetColor'), ('TUIColorEffector', 'PalTarget2', 'TargetColor2'),
]


class Renderer:
    def __init__(self, tree: UITree, textures: Textures, screen=(1920, 1080), scale=1.0, hud_opacity=1.0):
        self.tree = tree
        self.tex = textures
        self.schema = Schema()
        self.W, self.H = screen
        self.scale = scale
        self.hud_opacity = hud_opacity
        self.geom = {}         # id(node) -> dict(x,y,w,h, ax,ay)  logical units, x/y relative to parent
        self.rt = {}           # id(node) -> runtime overrides
        self.extra = {}        # id(node) -> list of callables drawing after the node's own content
        self.slot_draw = {}    # id(node) -> callable drawn INSTEAD of that (hidden) child, at its slot
        self.under = {}        # id(node) -> callables drawn after the node's own content, BEFORE its children
        self.engine_overlays = []  # callables(ctx) in screen px, drawn before any UI (engine 3D-pass overlays)
        self.place = {}        # id(node) -> screen rect override
        self.report = []
        self.drawn = []        # (path, tag, screen rect) for --rects
        self._tint_cache = {}
        self.no_placeholders = False
        self.palette = {}      # entry -> '#RRGGBB'
        self.palette_name = None
        self.faces, self.avail = font_table(tree)
        self._cont = {}        # container (Composite/VolumePage) layouts
        self.stf = None        # stf.StringTables when --strings is given
        self.unresolved_strings = set()
        self.anim_t = 0.0      # seconds since the scenario started (Animator)
        self.ui_clock0 = 0.0   # global UI clock at scenario start, seconds (ImageStyle frames)
        self.deformers = {}    # id(widget) -> (deformer node, seconds since it was executed)
        self._wave = []        # active DeformerWave stack while drawing
        self._wave_cum = (0.0, 0.0)
        self._glyphs = {}
        self.text_shadow = 'auto'
        self.font_report = set()
        self.strings = {}
        self._font_files = {}
        self._clip = None      # current clip rectangle in unrotated UI units (UICanvasState::ClippingRect)
        self._rotated = False  # True below a rotated widget: the client then clips nothing it draws
        self._copied = {}      # id(node) -> does it belong to a HUD page (shown as a copy)?
        self._live = {}        # id(page) -> its children that packing resizes again after a script changed their size
        self._active_scripts = []

    # -------------------------------------------------- palette (UIPalette)
    def set_palette(self, name='Alpha_Blue', space=True):
        """Load /styles.space.palette.<name> (space HUD) or /styles.palette.<name>. A space HUD
        palette without SpaceEnabled falls back to Alpha_Blue (CuiPreferences::setPaletteName)."""
        self.palette, self.palette_name = {}, None
        if not name:
            return
        folder = self.tree.resolve('/styles.space.palette' if space else '/styles.palette')
        if folder is None:
            self.report.append('palette folder not found; Color attributes used as-is')
            return
        pals = {c.name.lower(): c for c in folder.named_children() if c.tag == 'Palette'}
        pal = pals.get(name.lower())
        if pal is not None and space and not boolv(pal.get('SpaceEnabled'), False):
            pal = pals.get('alpha_blue')
        if pal is None:
            self.report.append(f'palette {name!r} not found; available: {", ".join(sorted(pals))}')
            return
        raw = {a.name.lower(): a.value for a in pal.attrs if a.name != 'Name'}
        def res(k, depth=0):
            v = raw.get(k)
            if v is None or depth > 8:
                return None
            if re.fullmatch(r'\s*#[0-9A-Fa-f]{6}\s*', v):
                return v.strip()
            return res(v.lower(), depth + 1)
        self.palette = {k: res(k) for k in raw if res(k)}
        self.palette_name = pal.name

    def col(self, n, prop, default=(1.0, 1.0, 1.0)):
        """Effective colour of a property: runtime override > palette entry > attribute."""
        v = self.r(n, prop)
        if v is not None:
            return color(v, default) if isinstance(v, str) else tuple(v)
        if self.palette:
            for tid, palprop, target in PAL_MAP:
                if target.lower() == prop.lower():
                    entry = n.get(palprop)
                    if entry and self.schema.isa(n.tag, tid):
                        c = self.palette.get(entry.lower())
                        if c:
                            return color(c, default)
        return color(n.get(prop), default)

    # -------------------------------------------------- tree helpers
    def is_widget(self, n: Node):
        return self.schema.isa(n.tag, 'TUIWidget')

    def wparent(self, n: Node):
        p = n.parent
        while p is not None and p.tag == 'include':
            p = p.parent
        return p

    def r(self, n, key, default=None):
        return self.rt.get(id(n), {}).get(key, default)

    def set_rt(self, n, **kw):
        self.rt.setdefault(id(n), {}).update(kw)

    # -------------------------------------------------- layout
    def authored(self, n):
        loc = ints(n.get('Location'), 2) or [0, 0]
        size = ints(n.get('Size'), 2) or [0, 0]
        mse = ints(n.get('MinimumScrollExtent'), 2) or [0, 0]
        ext = [max(size[0], mse[0]), max(size[1], mse[1])]
        return loc, size, ext

    def layout(self, n: Node):
        g = self.geom.get(id(n))
        if g is not None:
            return g
        p = self.wparent(n)
        if p is None or n is self.tree.root:
            w, h = self.W / self.scale, self.H / self.scale
            g = dict(x=0, y=0, w=int(round(w)), h=int(round(h)), ax=0.0, ay=0.0)
            self.geom[id(n)] = g
            return g
        pg = self.layout(p)
        loc, size = self._packed(n, p, pg)
        if p.tag in ('Composite', 'VolumePage'):
            cont = self.container(p, pg)
            if id(n) in cont:
                loc, size = cont[id(n)]
        o = self.rt.get(id(n), {})
        if 'size' in o:
            size = list(o['size'])
        if 'center_at' in o:   # point in parent space: SetLocation(UIPoint, true) = pt - size / 2, whole units
            cx, cy = o['center_at']
            loc = [int(cx) - size[0] // 2, int(cy) - size[1] // 2]
        if o.get('center'):    # UIWidget::Center(): (parent - size) / 2 in whole units
            loc = [trunc_div(pg['w'] - size[0], 2), trunc_div(pg['h'] - size[1], 2)]
        if 'loc' in o:
            loc = list(o['loc'])
        if id(n) in self.place:        # screen-px rect from the user's saved layout
            x, y, w, h = self.place[id(n)]
            s = self.scale
            size = [int(round(w / s)), int(round(h / s))]
            loc = [int(round(x / s - pg['ax'])), int(round(y / s - pg['ay']))]
        g = dict(x=loc[0], y=loc[1], w=size[0], h=size[1], ax=pg['ax'] + loc[0], ay=pg['ay'] + loc[1])
        self.geom[id(n)] = g
        return g

    def _packed(self, n, p, pg, own_size=True):
        """UIPacking result for n inside parent p (actual parent geometry pg). own_size: a size set by code or by a
        script counts more than the packed one."""
        _, _, pext0 = self.authored(p)
        p1 = (pg['w'], pg['h'])
        loc0, size0, _ = self.authored(n)
        st = axis_tokens(n.get('PackSize'))
        lt = axis_tokens(n.get('PackLocation'))
        size = [pack_size(parse_size_token(st[i]) if st[i] else None, size0[i], pext0[i], p1[i]) for i in (0, 1)]
        mn = ints(n.get('MinimumSize'), 2) or [0, 0]
        mx = ints(n.get('MaximumSize'), 2) or [16384, 16384]
        size = [min(mx[i], max(mn[i], size[i])) for i in (0, 1)]
        loc = [pack_loc(parse_loc_token(lt[i]) if lt[i] else None, loc0[i], size0[i], pext0[i], size[i], p1[i])
               for i in (0, 1)]
        if own_size and 'size' in self.rt.get(id(n), {}):
            size = list(self.rt[id(n)]['size'])
        return loc, size

    def container(self, p, pg):
        """Positions of the visible children of a Composite (UIComposite::Pack) or VolumePage
        (UIVolumePage::Pack). -> {id(child): (loc, size)}"""
        key = id(p)
        if key in self._cont:
            return self._cont[key]
        self._cont[key] = {}          # guard against recursion
        kids = [c for c in p.named_children() if self.is_widget(c) and self.visible(c)]
        base = {id(c): self._packed(c, p, pg) for c in kids}
        out = {}
        W, H = pg['w'], pg['h']
        if p.tag == 'VolumePage':
            cell = ints(p.get('CellSize'), 2) or [32, 32]
            pad = ints(p.get('CellPadding'), 2) or [2, 2]
            fixed = ints(p.get('CellCountFixed'), 2) or [0, 0]
            if fixed[0]:
                cell[0] = (W - pad[0] * (fixed[0] + 1)) // fixed[0]
            if fixed[1]:
                cell[1] = (H - pad[1] * (fixed[1] + 1)) // fixed[1]
            pc = (cell[0] + pad[0], cell[1] + pad[1])
            maxw = pad[0] + (len(kids) // fixed[1]) * pc[0] if fixed[1] else W
            x, y = pad[0], pad[1]
            for c in kids:
                loc, size = base[id(c)]
                out[id(c)] = ([x, y], size)
                mx = (ints(c.get('MaximumSize'), 2) or [16384, 16384])[0]
                add = cell[0] if (size[0] < cell[0] < mx) else size[0]
                x += add + pad[0]
                if x + pc[0] > maxw:
                    x, y = pad[0], y + pad[1] + cell[1]
            self._cont[key] = out
            return out
        vert = (p.get('Orientation') or 'Vertical').lower().startswith('v')
        st = (p.get('SpacingType') or 'Spread').lower()
        padding = (p.get('Padding') or 'Internal').lower()
        align = (p.get('Alignment') or 'Front').lower()
        spacing = int(flt(p.get('Spacing'), 0))
        ax = 1 if vert else 0
        length = H if vert else W
        sizes = {id(c): list(base[id(c)][1]) for c in kids}
        locs = {id(c): list(base[id(c)][0]) for c in kids}
        n_ = len(kids)
        if not n_:
            self._cont[key] = out
            return out
        if st == 'fill':
            total = length
            start = 0
            if padding in ('external', 'both'):
                start = spacing // 2
                total -= spacing
            if padding in ('internal', 'both'):
                total -= spacing * (n_ - 1)
            seg = total // n_
            last = seg + (total % n_ if boolv(p.get('FillRemainder'), True) else 0)
            for i, c in enumerate(kids):
                want = last if i == n_ - 1 else seg
                tok = parse_size_token(axis_tokens(c.get('PackSize'))[ax] or '')
                if tok and tok[0] == 'u':
                    want = int(want * tok[1])
                mx = (ints(c.get('MaximumSize'), 2) or [16384, 16384])[ax]
                mn = (ints(c.get('MinimumSize'), 2) or [0, 0])[ax]
                sizes[id(c)][ax] = min(mx, max(mn, want))
            pt = start
        else:
            sp = spacing if st in ('constant', 'skinned') else 0
            pt = sp // 2 if padding in ('external', 'both') else 0
            start = pt
        for i, c in enumerate(kids):
            if st != 'fill' and c.tag == 'Text':
                tw, th = self.text_extent(c)
                if not vert:
                    sizes[id(c)][0] = tw
                elif st in ('constant', 'skinned', 'spread'):
                    sizes[id(c)][1] = max(th, sizes[id(c)][1]) if not c.get('Size') else sizes[id(c)][1]
            locs[id(c)][ax] = pt
            pt += sizes[id(c)][ax]
            gap = spacing if (st != 'spread' or False) else 0
            if padding in ('internal', 'both') and i != n_ - 1:
                pt += gap
        if st != 'fill' and padding in ('external', 'both'):
            pt += (spacing if st != 'spread' else 0) // 2
        diff = length - pt
        if diff > 0:
            if st in ('constant', 'fill', 'skinned'):
                if align != 'front':
                    d = diff // 2 if align == 'center' else diff
                    for c in kids:
                        locs[id(c)][ax] += d
            elif st == 'spread':
                ext = intl = intl_last = ext_last = 0
                if padding == 'external':
                    ext, ext_last = diff // 2, diff // 2 + diff % 2
                elif padding == 'internal' and n_ >= 2:
                    intl, intl_last = diff // (n_ - 1), diff // (n_ - 1) + diff % (n_ - 1)
                elif padding == 'both':
                    intl = intl_last = diff // n_
                    ext = intl // 2
                q = ext
                for i, c in enumerate(kids):
                    if n_ > 1:
                        q += intl_last if i == n_ - 1 else (intl if i > 0 else 0)
                    locs[id(c)][ax] = q
                    q += sizes[id(c)][ax]
        for c in kids:
            out[id(c)] = (locs[id(c)], sizes[id(c)])
        self._cont[key] = out
        return out

    def relayout(self):
        self.geom.clear()
        self._cont.clear()

    def screen_rect(self, n):
        g = self.layout(n)
        s = self.scale
        return [g['ax'] * s, g['ay'] * s, g['w'] * s, g['h'] * s]

    # -------------------------------------------------- HUD copies
    def is_copied(self, n):
        """The client shows a COPY of the HUD pages (SwgCuiHud::internalCreateFreshHud). Copying goes
        through text, so an Ellipse's own floats end up with 2 decimals and its default colours become explicit."""
        k = id(n)
        if k not in self._copied:
            top = self.tree.full_path(n).lower().lstrip('/').split('.', 1)[0]
            self._copied[k] = top in ('hudspace', 'groundhud')
        return self._copied[k]

    def ell(self, n, key, default):
        """Float property of an Ellipse as the client ends up with it. Values set by code are not rounded."""
        v = self.r(n, key)
        if v is not None:
            return flt(v, default)
        v = flt(n.get(key), default)
        return round2(v) if self.is_copied(n) else v

    # -------------------------------------------------- scripts (UIScriptEngine)
    SCRIPT_PROPS = {'visible': 'Visible', 'text': 'Text', 'localtext': 'Text', 'color': 'Color', 'opacity': 'Opacity',
                    'rotation': 'Rotation', 'textcolor': 'TextColor', 'backgroundcolor': 'BackgroundColor',
                    'backgroundopacity': 'BackgroundOpacity', 'backgroundtint': 'BackgroundTint',
                    'arcbegin': 'ArcBegin', 'arcend': 'ArcEnd', 'thickness': 'Thickness',
                    'thicknessouter': 'ThicknessOuter', 'innerradiuscolor': 'InnerRadiusColor',
                    'innerradiusopacity': 'InnerRadiusOpacity', 'circlesegments': 'CircleSegments'}
    ELLIPSE_FLOATS = ('ArcBegin', 'ArcEnd', 'Thickness', 'ThicknessOuter', 'InnerRadiusOpacity')

    def _script_target(self, ctx, path):
        """Follow '/', '../', 'parent.' and child names like Get/SetProperty. -> (node, property) or (None, None)"""
        if path.startswith('/'):
            ctx, path = self.tree.root, path[1:]
        while ctx is not None:
            if path.startswith('../'):
                ctx, path = self.wparent(ctx), path[3:]
            elif path.lower().startswith('parent.') and not any(
                    c.name.lower() == 'parent' for c in ctx.named_children()):
                ctx, path = self.wparent(ctx), path[7:]
            elif '.' in path:
                head, _, rest = path.partition('.')
                ctx = next((c for c in ctx.named_children() if c.name.lower() == head.lower()), None)
                path = rest
            else:
                return ctx, path
        return None, None

    def script_get(self, ctx, path):
        n, prop = self._script_target(ctx, path)
        if n is None:
            return None
        p = prop.lower()
        if p == 'visible':
            return 'true' if self.visible(n) else 'false'
        if p in ('size', 'sizex', 'sizey', 'location', 'locationx', 'locationy'):
            g = self.layout(n)
            a, b = (g['w'], g['h']) if p.startswith('size') else (g['x'], g['y'])
            return str(a) if p.endswith('x') else str(b) if p.endswith('y') else f'{a},{b}'
        if p in ('text', 'localtext'):
            return self.text_of(n)
        v = self.r(n, self.SCRIPT_PROPS.get(p, prop))
        if v is None:
            v = n.get(prop)
            v = unescape_value(v) if v is not None else None
        if v is not None and n.tag == 'Ellipse' and self.SCRIPT_PROPS.get(p) in self.ELLIPSE_FLOATS:
            v = '%0.2f' % flt(v)          # UIEllipse::GetProperty
        return None if v is None else str(v)

    def script_set(self, ctx, path, value):
        n, prop = self._script_target(ctx, path)
        if n is None or not self.is_widget(n):
            return
        p = prop.lower()
        if p == 'visible':
            if value.lower() in ('true', 'false'):
                self.set_visible(n, value.lower() == 'true')
        elif p in ('sizex', 'sizey', 'locationx', 'locationy') and not re.fullmatch(r'\s*-?\d+(\.\d*)?\s*', value):
            return                 # e.g. the text of a path that did not resolve: the client ignores it
        elif p in ('size', 'sizex', 'sizey'):
            g = self.layout(n)
            m = re.findall(r'-?\d+(?:\.\d*)?', value)
            if not m:
                return
            w, h = g['w'], g['h']
            if p == 'size':
                if len(m) < 2:
                    return
                w, h = int(float(m[0])), int(float(m[1]))
            elif p == 'sizex':
                w = int(float(m[0]))
            else:
                h = int(float(m[0]))
            self.set_size(n, w, h)
        elif p in ('location', 'locationx', 'locationy'):
            g = self.layout(n)
            m = [int(float(v)) for v in re.findall(r'-?\d+(?:\.\d*)?', value)]
            if m:
                loc = m[:2] if p == 'location' and len(m) > 1 else [m[0], g['y']] if p == 'locationx' else [g['x'], m[0]]
                self.set_rt(n, loc=loc)
                self.relayout()
        elif p == 'pack':
            self.relayout()
        elif p in self.SCRIPT_PROPS:
            self.set_rt(n, **{self.SCRIPT_PROPS[p]: value})
        else:
            self.report.append(f'script sets {self.tree.full_path(n)}.{prop}: not shown by the preview')

    def run_event(self, n, event):
        """UIWidget::SendCallback: run the widget's own script. A script already running on it is not re-entered."""
        script = n.get(event)
        if not script or len(self._active_scripts) > 40:
            return
        script = unescape_value(script)
        key = (id(n), script)
        if key in self._active_scripts:
            return
        self._active_scripts.append(key)
        try:
            uiscript.run(script, lambda p: self.script_get(n, p), lambda p, v: self.script_set(n, p, v))
        finally:
            self._active_scripts.remove(key)

    def set_visible(self, n, on):
        """UIWidget::SetVisible: the event runs only when the value changes."""
        if self.visible(n) == on:
            return
        self.set_rt(n, Visible=on)
        self.relayout()
        self.run_event(n, 'OnShow' if on else 'OnHide')

    def set_size(self, n, w, h):
        """UIWidget::SetSize: clamp to MinimumSize/MaximumSize, then OnSizeChanged if it changed."""
        mn = ints(n.get('MinimumSize'), 2) or [0, 0]
        mx = ints(n.get('MaximumSize'), 2) or [16384, 16384]
        g = self.layout(n)
        size = (min(mx[0], max(mn[0], int(w))), min(mx[1], max(mn[1], int(h))))
        if size == (g['w'], g['h']):
            return
        self.set_rt(n, size=size)
        self.relayout()
        self.run_event(n, 'OnSizeChanged')

    def pack_children(self, p):
        """UIPage::Pack for the children a script has resized: a proportional PackSize ('1', '0.5') gives them their
        share of the page again, and that runs OnSizeChanged. This is what drives a script once per drawn frame."""
        kids = self._live.get(id(p))
        if kids is None:
            kids = []
            for c in p.named_children():
                toks = [parse_size_token(t) if t else None for t in axis_tokens(c.get('PackSize'))]
                if c.get('OnSizeChanged') and self.is_widget(c) and any(t and t[0] == 'u' for t in toks):
                    kids.append((c, [bool(t) and t[0] == 'u' for t in toks]))
            self._live[id(p)] = kids
        for c, share in kids:
            own = self.r(c, 'size')
            if own is None:
                continue
            packed = self._packed(c, p, self.layout(p), own_size=False)[1]
            self.set_size(c, *[packed[i] if share[i] else own[i] for i in (0, 1)])

    # -------------------------------------------------- styles / sources
    def resolve(self, path, frm):
        if not path:
            return None
        return self.tree.resolve(unescape_value(path), frm)

    def image_source(self, n):
        """-> (shader, texture, rect or None, ok)"""
        st = n.get('Style')
        if st:
            s = self.resolve(st, n)
            if s is not None and s.tag == 'ImageStyle':
                frames = [c for c in s.children if c.tag in ('ImageFrame',)]
                src = s if not frames else self.style_frame(s, frames)
                sh, tx = split_resource(src.get('Source') or s.get('Source'))
                return sh, tx, ints(src.get('SourceRect') or s.get('SourceRect'), 4)
        sh, tx = split_resource(n.get('SourceResource'))
        return sh, tx, ints(n.get('SourceRect'), 4)

    def image_offset(self, n, w, h):
        """Offset + OffsetProportional (% of the drawn size) of an Image's ImageStyle or its current ImageFrame
        (UIImageFragment::Render, integer maths)."""
        s = self.resolve(n.get('Style'), n) if n.get('Style') else None
        if s is None or s.tag != 'ImageStyle':
            return 0, 0
        frames = [c for c in s.children if c.tag == 'ImageFrame']
        src = self.style_frame(s, frames) if frames else s
        o, p = ints(src.get('Offset'), 2) or [0, 0], ints(src.get('OffsetProportional'), 2) or [0, 0]
        return o[0] + trunc_div(p[0] * w, 100), o[1] + trunc_div(p[1] * h, 100)

    def style_frame(self, s, frames):
        """Port of UIImageStyle::GetFrame. The clock is the GLOBAL UI clock (ticks of 1/60 s since start,
        UIWidget::GetAnimationState), so every image using one style animates in sync."""
        if len(frames) <= 1:
            return frames[0]
        t = self.anim_t + float(self.ui_clock0)
        play = flt(s.get('Playtime'), 1.0) or 1.0
        rev, loop = boolv(s.get('Reversing'), False), boolv(s.get('Loop'), True)
        if t >= play:
            if rev or loop:
                t = math.fmod(t, play)
            else:
                return frames[-1]
        durs = [max(1, int(flt(f.get('Duration'), 1))) for f in frames]
        total = sum(durs)
        want = 0
        if rev and len(frames) > 2:
            lm = 1.0 + (len(frames) - 2) / len(frames)
            want = int((t * lm / play) * total)
            if want > total:
                want = int(lm * total - want)
        elif loop:
            want = int((t / play) * total)
        acc = 0
        for f, d in zip(frames, durs):
            acc += d
            if acc > want:
                return f
        return frames[-1]

    def rect_style(self, n):
        rs = n.get('RStyleDefault')
        if not rs and n.tag == 'Button':          # buttons draw their ButtonStyle's rectangle style
            bs = self.resolve(n.get('Style'), n)
            if bs is not None and bs.tag == 'ButtonStyle' and bs.get('RStyleDefault'):
                return self._rect_style_from(bs.get('RStyleDefault'), bs)
        if not rs:
            return None
        return self._rect_style_from(rs, n)

    def _rect_style_from(self, rs, frm):
        s = self.resolve(rs, frm)
        if s is None or s.tag != 'RectangleStyle':
            return None
        pieces = {}
        for k in ('North', 'NorthEast', 'NorthWest', 'South', 'SouthEast', 'SouthWest', 'East', 'West', 'Center'):
            ref = s.get(k)
            if ref:
                im = self.resolve(ref, s)
                if im is not None and im.tag == 'ImageStyle':
                    sh, tx = split_resource(im.get('Source'))
                    pieces[k] = (sh, tx, ints(im.get('SourceRect'), 4))
        return pieces, self.col(s, 'Color'), flt(s.get('Opacity'), 1.0)

    # -------------------------------------------------- pixel sources
    def tinted(self, tex_name, rect, rgb, alpha):
        """Return (cairo ImageSurface premultiplied, sw, sh, flipx, flipy) for a texture sub-rect."""
        key = (tex_name, tuple(rect) if rect else None, tuple(round(c, 3) for c in rgb), round(alpha, 3))
        if key in self._tint_cache:
            return self._tint_cache[key]
        arr = self.tex.get(tex_name)
        if arr is None:
            self._tint_cache[key] = None
            return None
        H, W = arr.shape[:2]
        if rect:
            l, t, r_, b = rect
        else:
            l, t, r_, b = 0, 0, W, H
        fx, fy = r_ < l, b < t
        x0, x1 = sorted((l, r_))
        y0, y1 = sorted((t, b))
        x0, x1 = max(0, x0), min(W, x1)
        y0, y1 = max(0, y0), min(H, y1)
        if x1 <= x0 or y1 <= y0:
            self._tint_cache[key] = None
            return None
        sub = arr[y0:y1, x0:x1].copy()
        if fx:
            sub = sub[:, ::-1]
        if fy:
            sub = sub[::-1]
        a = sub[..., 3] * alpha
        out = np.empty(sub.shape[:2] + (4,), np.uint8)
        out[..., 2] = np.clip(sub[..., 0] * rgb[0] * a * 255 + .5, 0, 255)
        out[..., 1] = np.clip(sub[..., 1] * rgb[1] * a * 255 + .5, 0, 255)
        out[..., 0] = np.clip(sub[..., 2] * rgb[2] * a * 255 + .5, 0, 255)
        out[..., 3] = np.clip(a * 255 + .5, 0, 255)
        h, w = out.shape[:2]
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        stride = surf.get_stride()
        buf = np.frombuffer(surf.get_data(), np.uint8).reshape(h, stride)
        buf[:, :w * 4] = out.reshape(h, w * 4)
        surf.mark_dirty()
        res = (surf, w, h)
        self._tint_cache[key] = res
        return res

    def blit(self, ctx, shader, tex, rect, x, y, w, h, rgb, alpha):
        if w <= 0 or h <= 0 or alpha <= 0:
            return
        res = self.tinted(tex, rect, rgb, alpha)
        if res is None:
            if not self.no_placeholders:
                self.placeholder(ctx, x, y, w, h, rgb, alpha, tex)
            return
        surf, sw, sh = res
        ctx.save()
        ctx.rectangle(x, y, w, h)
        ctx.clip()
        ctx.translate(x, y)
        ctx.scale(w / sw, h / sh)
        ctx.set_source_surface(surf, 0, 0)
        ctx.get_source().set_filter(cairo.FILTER_BILINEAR)
        ctx.get_source().set_extend(cairo.EXTEND_PAD)
        ctx.set_operator(cairo.OPERATOR_ADD if is_additive(shader) else cairo.OPERATOR_OVER)
        ctx.paint()
        ctx.restore()

    def placeholder(self, ctx, x, y, w, h, rgb, alpha, label):
        ctx.save()
        ctx.rectangle(x, y, w, h)
        ctx.clip()
        ctx.set_source_rgba(rgb[0], rgb[1], rgb[2], 0.18 * alpha)
        ctx.paint()
        ctx.set_source_rgba(rgb[0], rgb[1], rgb[2], 0.55 * alpha)
        ctx.set_line_width(1.0 / self.scale)
        step = 6
        for i in range(int(-h), int(w), step):
            ctx.move_to(x + i, y + h)
            ctx.line_to(x + i + h, y)
        ctx.stroke()
        ctx.rectangle(x + .5 / self.scale, y + .5 / self.scale, w - 1 / self.scale, h - 1 / self.scale)
        ctx.stroke()
        ctx.restore()

    # -------------------------------------------------- drawing
    def opacity_of(self, n, canvas_opacity):
        op = flt(self.r(n, 'Opacity', n.get('Opacity')), 1.0) * canvas_opacity
        rel = flt(n.get('OpacityRelativeMin'), 0.0)
        actual = op * (1.0 - rel) + rel
        if op < rel and op < 0.2:
            actual *= op / 0.2
        return actual

    def visible(self, n):
        v = self.r(n, 'Visible')
        if v is not None:
            return v
        return boolv(n.get('Visible'), True)

    def draw(self, ctx, n: Node, canvas_rgb=(1, 1, 1), canvas_op=1.0, force=False):
        if not self.is_widget(n):
            return
        if not force and not self.visible(n):
            return
        g = self.layout(n)
        saved_clip, saved_rot = self._clip, self._rotated
        if not self.enter_clip(ctx, g):
            return
        self.pack_children(n)        # UIPage::Render packs first, then draws
        ctx.save()
        self.apply_clip(ctx, g)
        dfm = self.deformers.get(id(n))
        pushed_wave = False
        if dfm is not None:          # deformers move vertices AFTER clipping (UICanvas::Deform)
            if dfm[0].tag == 'DeformerRotate':
                self.apply_rotate_deformer(ctx, dfm[0], dfm[1], g)
            elif dfm[0].tag == 'DeformerWave':
                self._wave.append(dfm)
                pushed_wave = True
        saved_cum = self._wave_cum
        if self._wave:
            self.apply_wave(ctx, g)
        ctx.translate(g['x'], g['y'])
        rot = flt(self.r(n, 'Rotation', n.get('Rotation')), 0.0)
        if rot:
            self._rotated = True
            ctx.reset_clip()
            ctx.translate(g['w'] // 2, g['h'] // 2)
            ctx.rotate(rot * 2 * math.pi)
            ctx.translate(-(g['w'] // 2), -(g['h'] // 2))
        own = self.col(n, 'Color')
        shade = flt(n.get('PalShade'), 1.0)
        own = tuple(min(1.0, c * shade) for c in own)
        rgb = tuple(canvas_rgb[i] * own[i] for i in range(3))
        op = self.opacity_of(n, canvas_op)
        self.drawn.append((self.tree.full_path(n), n.tag, self._abs_bbox(ctx, g['w'], g['h'])))
        self.draw_background(ctx, n, g, rgb, op)
        tag = n.tag
        if tag == 'Ellipse':
            self.draw_ellipse(ctx, n, g, op)
        elif self.schema.isa(tag, 'TUIImage'):
            self.draw_image(ctx, n, g, rgb, op)
        elif tag == 'Text':
            self.draw_text(ctx, n, g, rgb, op)
        elif tag == 'Button':
            self.draw_button(ctx, n, g, rgb, op)
        for fn in self.under.get(id(n), []):
            fn(ctx, rgb, op)
        # children in reverse file order (first child drawn last = on top)
        kids = [c for c in n.named_children() if self.is_widget(c)]
        for c in reversed(kids):
            if id(c) in self.slot_draw:
                self.slot_draw[id(c)](ctx, rgb, op)
                continue
            self.draw(ctx, c, rgb, op)
        for fn in self.extra.get(id(n), []):
            fn(ctx, rgb, op)
        ctx.restore()
        self._clip, self._rotated = saved_clip, saved_rot
        self._wave_cum = saved_cum
        if pushed_wave:
            self._wave.pop()

    def enter_clip(self, ctx, g):
        """UICanvas::Clip: intersect the clip rectangle with the widget's, ignoring rotation.
        False = no overlap, the widget and its children are skipped."""
        l, t, r_, b = g['ax'], g['ay'], g['ax'] + g['w'], g['ay'] + g['h']
        if self._clip is not None:
            cl, ct, cr, cb = self._clip
            l, t, r_, b = max(l, cl), max(t, ct), min(r_, cr), min(b, cb)
        if r_ <= l or b <= t:
            return False
        self._clip = (l, t, r_, b)
        return True

    def apply_clip(self, ctx, g):
        """Pictures are cut at the clip rectangle only while nothing in the chain is rotated (UICanvas::BltFrom)."""
        if not self._rotated:
            ctx.rectangle(g['x'], g['y'], g['w'], g['h'])
            ctx.clip()

    # -------------------------------------------------- deformers
    def apply_rotate_deformer(self, ctx, d, t, g):
        """UIDeformerRotate::Deform as an affine map about the focus point (both modes are affine).
        t = deformer seconds (its clock runs 1.8x real time, see Animator)."""
        dur, delay = flt(d.get('DurationInSeconds'), 0.5), flt(d.get('StartDelayInSeconds'), 0.0)
        total = dur + delay
        hold = boolv(d.get('RotateStopThenHold'), True)
        if t < delay or (not hold and t >= total) or total <= 0:
            return                                         # not triggered yet / finished: identity
        hor, ver = boolv(d.get('HorizontalActive'), True), boolv(d.get('VerticalActive'), True)
        if boolv(d.get('FromTheCenter'), True):
            fx, fy = g['w'] / 2, g['h'] / 2
        else:
            fx = 0.0 if boolv(d.get('HorizontalRight'), True) else g['w']
            fy = 0.0 if boolv(d.get('VerticalDown'), True) else g['h']
        fx, fy = fx + g['x'], fy + g['y']
        tl = min(1.0, max(0.0, t / total))
        f = 3 * tl * tl - 2 * tl ** 3                     # nonLinearInterpolate (smoothstep)
        if boolv(d.get('SlideIn'), False):
            if tl >= 1:
                return
            sx_, sy_ = (f if hor else 1.0), (f if ver else 1.0)
            m = cairo.Matrix(sx_, 0, 0, sy_, fx - sx_ * fx, fy - sy_ * fy)
        else:
            c0 = 4.71                                     # c_startRotation
            r0 = c0 + math.radians(flt(d.get('RotateStartDegrees'), 0.0))
            r1 = c0 + math.radians(flt(d.get('RotateStopDegrees'), 360.0))
            r = r0 + (r1 - r0) * f
            sr, cr = math.sin(r), math.cos(r)
            # out - focus = M (focus - p), M = [[sin r, cos r], [-cos r, sin r]]
            a, b, c_, dd = -sr, -cr, cr, -sr               # out = focus + A (p - focus), A = -M
            if not hor:
                a, b = 1.0, 0.0
            if not ver:
                c_, dd = 0.0, 1.0
            m = cairo.Matrix(a, c_, b, dd, fx - a * fx - b * fy, fy - c_ * fx - dd * fy)
        if abs(m.xx * m.yy - m.xy * m.yx) < 1e-6:
            m = cairo.Matrix(max(m.xx, 1e-3), m.yx, m.xy, max(m.yy, 1e-3), m.x0, m.y0)
        ctx.transform(m)

    def apply_wave(self, ctx, g):
        """UIDeformerWave: every vertex moves by sin(rate*pi*phase)*strength in SCREEN pixels.
        Approximation: one offset per widget, taken at its undeformed screen top-left."""
        dx0, dy0 = ctx.user_to_device(g['x'], g['y'])
        ux, uy = dx0 - self._wave_cum[0], dy0 - self._wave_cum[1]
        ox = oy = 0.0
        for d, t in self._wave:
            rate = (flts(d.get('WaveFrequency'), 2) or [1.0, 1.0])
            stren = (flts(d.get('WaveStrength'), 2) or [1.0, 1.0])
            if boolv(d.get('WaveSingleShot'), False):
                dur = flt(d.get('WaveDuration'), 3.0)
                if dur <= 0 or t >= dur:
                    continue
                k = t / dur
                re = flts(d.get('WaveFrequencyEnd'), 2) or rate
                se = flts(d.get('WaveStrengthEnd'), 2) or stren
                rx, ry = rate[0] + (re[0] - rate[0]) * k, rate[1] + (re[1] - rate[1]) * k
                sx_, sy_ = stren[0] + (se[0] - stren[0]) * k, stren[1] + (se[1] - stren[1]) * k
                ox += math.sin(rx * math.pi * (t + ux)) * sx_
                oy += math.sin(ry * math.pi * (t + uy)) * sy_
            else:
                tt = math.fmod(t, 10000.0)
                ox += math.sin(rate[0] * math.pi * tt * ux) * stren[0]
                oy += math.sin(rate[1] * math.pi * tt * uy) * stren[1]
        ddx, ddy = ox - self._wave_cum[0], oy - self._wave_cum[1]
        ux_, uy_ = ctx.device_to_user_distance(ddx, ddy)
        ctx.translate(ux_, uy_)
        self._wave_cum = (ox, oy)

    def _abs_bbox(self, ctx, w, h):
        pts = [ctx.user_to_device(x, y) for x, y in ((0, 0), (w, 0), (0, h), (w, h))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return [round(min(xs)), round(min(ys)), round(max(xs) - min(xs)), round(max(ys) - min(ys))]

    def draw_background(self, ctx, n, g, rgb, op):
        bop = flt(self.r(n, 'BackgroundOpacity', n.get('BackgroundOpacity')), 0.0)
        if bop <= 0:
            return
        tint = self.col(n, 'BackgroundTint')
        brgb = tuple(rgb[i] * tint[i] for i in range(3))
        a = op * bop
        rs = self.rect_style(n)
        if rs is None or 'Center' not in rs[0]:
            bc = self.col(n, 'BackgroundColor', (0, 0, 0))
            ctx.save()
            ctx.rectangle(0, 0, g['w'], g['h'])
            ctx.set_source_rgba(brgb[0] * bc[0], brgb[1] * bc[1], brgb[2] * bc[2], a)
            ctx.fill()
            ctx.restore()
        if rs is not None:
            pieces, scol, sop = rs
            crgb = tuple(brgb[i] * scol[i] for i in range(3))
            self.nine_slice(ctx, pieces, g['w'], g['h'], crgb, a * sop)

    def nine_slice(self, ctx, P, W, H, rgb, a):
        def sz(k):
            p = P.get(k)
            if not p or not p[2]:
                return (0, 0)
            l, t, r_, b = p[2]
            return (abs(r_ - l), abs(b - t))
        wW, eW, nH, sH = sz('West')[0], sz('East')[0], sz('North')[1], sz('South')[1]
        L, T, R, B = (wW if 'West' in P else 0), (nH if 'North' in P else 0), W - (eW if 'East' in P else 0), H - (sH if 'South' in P else 0)

        def put(k, x, y, w, h):
            p = P.get(k)
            if p and w > 0 and h > 0:
                self.blit(ctx, p[0], p[1], p[2], x, y, w, h, rgb, a)
        put('Center', L, T, R - L, B - T)
        okNE, okNW = 'NorthEast' in P and T and W - R, 'NorthWest' in P and T and L
        okSE, okSW = 'SouthEast' in P and H - B and W - R, 'SouthWest' in P and H - B and L
        if okNE:
            put('NorthEast', R, 0, W - R, T)
        if okNW:
            put('NorthWest', 0, 0, L, T)
        if okSE:
            put('SouthEast', R, B, W - R, H - B)
        if okSW:
            put('SouthWest', 0, B, L, H - B)
        put('West', 0, T if okNW else 0, L, (B if okSW else H) - (T if okNW else 0))
        put('East', R, T if okNE else 0, W - R, (B if okSE else H) - (T if okNE else 0))
        put('North', L if okNW else 0, 0, (R if okNE else W) - (L if okNW else 0), T)
        put('South', L if okSW else 0, B, (R if okSE else W) - (L if okSW else 0), H - B)

    def draw_image(self, ctx, n, g, rgb, op):
        sh, tx, rect = self.image_source(n)
        if not tx:
            return
        if not boolv(n.get('Stretch'), True) and rect:
            # unstretched: drawn at source size from top-left, clipped
            w, h = abs(rect[2] - rect[0]), abs(rect[3] - rect[1])
        else:
            w, h = g['w'], g['h']
        ox, oy = self.image_offset(n, w, h)
        self.blit(ctx, sh, tx, rect, ox, oy, w, h, rgb, op)

    def ellipse_quads(self, n, g):
        """Vertices of UIEllipse::Render. -> (thetas, quads, (sx, sy, irx, iry, orx, ory)); quad = inner_i, outer_i,
        inner_i+1, outer_i+1. The radii are NOT clamped: the client calls UIUtils::clamp and ignores its result,
        so a Thickness over half the Size puts the inner edge on the other side of the centre."""
        sx, sy = g['w'] * 0.5, g['h'] * 0.5
        ab, ae = self.ell(n, 'ArcBegin', 0.0), self.ell(n, 'ArcEnd', 1.0)
        pct = self.r(n, 'Percent', 1.0)
        th, tho = self.ell(n, 'Thickness', 1.0), self.ell(n, 'ThicknessOuter', 0.0)
        segs = int(flt(self.r(n, 'CircleSegments', n.get('CircleSegments')), 48))
        diff = abs(ae - ab)
        if ab < ae:
            a0, a1 = ab, ab + diff * pct
        else:
            a1, a0 = ab, ae + diff * (1.0 - pct)
        radii = (sx, sy, sx - th, sy - th, sx - tho, sy - tho)
        if segs <= 0:
            return [], [], radii
        step = 2 * math.pi / segs
        end = a1 * 2 * math.pi
        thetas, t = [], a0 * 2 * math.pi
        while t < end - 1e-7:
            thetas.append(t)
            t += step
        thetas.append(end)
        _, _, irx, iry, orx, ory = radii
        pts = [((sx + irx * math.cos(t), sy + iry * math.sin(t)), (sx + orx * math.cos(t), sy + ory * math.sin(t)))
               for t in thetas]
        return thetas, [(*pts[i], *pts[i + 1]) for i in range(len(pts) - 1)], radii

    def draw_ellipse(self, ctx, n, g, op):
        """Port of UIEllipse::Render. Vertex colours: inner = InnerRadiusColor (or Color),
        outer = Color; the canvas tint does NOT apply (engine uses vertex colours as-is)."""
        thetas, quads, (sx, sy, irx, iry, orx, ory) = self.ellipse_quads(n, g)
        if not quads:
            return
        outer = self.col(n, 'Color')
        if self.r(n, 'InnerRadiusColor') or n.get('InnerRadiusColor'):
            inner = color(self.r(n, 'InnerRadiusColor') or n.get('InnerRadiusColor'))
        else:                      # the HUD copy receives the default (white) as an explicit colour
            inner = (1.0, 1.0, 1.0) if self.is_copied(n) else outer
        own_op = flt(self.r(n, 'Opacity', n.get('Opacity')), 1.0)
        outer_a = op
        inner_a = (op / own_op if own_op > 1 / 512 else 0.0) * self.ell(n, 'InnerRadiusOpacity', 1.0)
        if inner_a >= 256 / 255.5:         # the client stores it in one byte without a limit
            self.report.append(f'note: {self.tree.full_path(n)}: the opacity of the inner edge is {inner_a:.2f}, above 1. '
                               f'It overflows in the client; drawn as 1 here')
        inner_a = min(1.0, inner_a)
        ctx.save()
        ctx.reset_clip()           # neither RenderQuad nor the vertex-coloured RenderLines looks at the clip rectangle
        line_segs = int(flt(n.get('LineSegments'), 0))
        if line_segs > 0:
            # LineSegments mode (UIEllipse::Render): wireframe, 1 screen-pixel lines, no texture.
            # Quirk kept from the engine: the INNER arc is drawn in Color (outer alpha) and the
            # OUTER arc in InnerRadiusColor (inner alpha); radial spokes every 1/(2*LineSegments)
            # turn from the arc start plus one at the arc end, gradient Color(inner end) -> InnerRadiusColor(outer end).
            lw = math.hypot(*ctx.device_to_user_distance(1, 0))
            ctx.set_line_width(lw or 1)
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            for rx, ry, rgb, a in ((irx, iry, outer, outer_a), (orx, ory, inner, inner_a)):
                ctx.new_path()
                for k, t_ in enumerate(thetas):
                    (ctx.move_to if k == 0 else ctx.line_to)(sx + rx * math.cos(t_), sy + ry * math.sin(t_))
                ctx.set_source_rgba(*rgb, a)
                ctx.stroke()
            lstep = 2 * math.pi / (line_segs * 2)
            spokes, t_ = [], thetas[0]
            while t_ < thetas[-1] - 1e-7:
                spokes.append(t_)
                t_ += lstep
            spokes.append(thetas[-1])
            for t_ in spokes:
                x0, y0 = sx + irx * math.cos(t_), sy + iry * math.sin(t_)
                x1, y1 = sx + orx * math.cos(t_), sy + ory * math.sin(t_)
                grad = cairo.LinearGradient(x0, y0, x1, y1)
                grad.add_color_stop_rgba(0, *outer, outer_a)
                grad.add_color_stop_rgba(1, *inner, inner_a)
                ctx.move_to(x0, y0); ctx.line_to(x1, y1)
                ctx.set_source(grad)
                ctx.stroke()
            ctx.restore()
            return
        sh, tx = split_resource(n.get('SourceResource'))
        texarr = self.tex.get(tx) if tx else None
        if tx and texarr is None and not self.no_placeholders:
            self.tex.missing.add(tx)
        blend = cairo.OPERATOR_ADD if is_additive(sh) else cairo.OPERATOR_OVER
        if texarr is None:
            self.fill_quads(ctx, quads, inner, inner_a, outer, outer_a, blend,
                            overlaps=min(irx, iry, orx, ory) < -1e-6 or thetas[-1] - thetas[0] > 2 * math.pi + 1e-6)
            ctx.restore()
            return
        # UVs (0,0),(1,0),(0,1),(1,1): the WHOLE texture is stretched over every
        # segment quad, u running inner->outer, v along the arc (UIEllipse::Render).
        self.textured_quads(ctx, quads, inner, inner_a, outer, outer_a, texarr, blend,
                            overlaps=min(irx, iry, orx, ory) < -1e-6 or thetas[-1] - thetas[0] > 2 * math.pi + 1e-6)
        ctx.restore()

    def textured_quads(self, ctx, quads, inner, inner_a, outer, outer_a, tex, blend, overlaps=False):
        """Quads with a texture, each as the client's two triangles (0,1,3) and (0,3,2): texture colour x vertex colour,
        opacity x opacity, bilinear filter. Coverage from 4 points per pixel, colour from the pixel's middle."""
        dev = [[ctx.user_to_device(*p) for p in q] for q in quads]
        xs, ys = [p[0] for q in dev for p in q], [p[1] for q in dev for p in q]
        x0, y0 = max(-2, math.floor(min(xs))), max(-2, math.floor(min(ys)))
        x1, y1 = min(self.W + 2, math.ceil(max(xs))), min(self.H + 2, math.ceil(max(ys)))
        if x1 <= x0 or y1 <= y0:
            return
        th, tw = tex.shape[:2]
        corner = [(0.0, 0.0, *inner, inner_a), (1.0, 0.0, *outer, outer_a), (0.0, 1.0, *inner, inner_a), (1.0, 1.0, *outer, outer_a)]
        layer = np.zeros((y1 - y0, x1 - x0, 4))
        for q in dev:
            part = np.zeros_like(layer) if overlaps else layer
            for tri in ((0, 1, 3), (0, 3, 2)):
                (ax, ay), (bx, by), (cx, cy) = (q[i] for i in tri)
                area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
                if abs(area) < 1e-9:
                    continue
                l, r_ = max(x0, math.floor(min(ax, bx, cx))), min(x1, math.ceil(max(ax, bx, cx)))
                t, b = max(y0, math.floor(min(ay, by, cy))), min(y1, math.ceil(max(ay, by, cy)))
                if r_ <= l or b <= t:
                    continue
                gx, gy = np.meshgrid(np.arange(l, r_, dtype=float), np.arange(t, b, dtype=float))

                def weights(dx, dy):
                    px, py = gx + dx - ax, gy + dy - ay
                    wb = (px * (cy - ay) - (cx - ax) * py) / area
                    wc = ((bx - ax) * py - px * (by - ay)) / area
                    return 1.0 - wb - wc, wb, wc
                cov = np.zeros(gx.shape)
                for dx, dy in ((0.375, 0.125), (0.875, 0.375), (0.125, 0.625), (0.625, 0.875)):
                    wa, wb, wc = weights(dx, dy)
                    cov += (wa >= 0) & (wb >= 0) & (wc >= 0)
                if not cov.any():
                    continue
                w = np.clip(np.stack(weights(0.5, 0.5)), 0.0, 1.0)
                w /= w.sum(axis=0)
                u, v, r1, g1, b1, a1 = (sum(w[k] * corner[i][j] for k, i in enumerate(tri)) for j in range(6))
                fx, fy = np.clip(u * tw - 0.5, 0, tw - 1), np.clip(v * th - 0.5, 0, th - 1)
                ix, iy = np.minimum(fx.astype(int), max(0, tw - 2)), np.minimum(fy.astype(int), max(0, th - 2))
                jx, jy = np.minimum(ix + 1, tw - 1), np.minimum(iy + 1, th - 1)
                kx, ky = (fx - ix)[..., None], (fy - iy)[..., None]
                c = ((tex[iy, ix] * (1 - kx) + tex[iy, jx] * kx) * (1 - ky) + (tex[jy, ix] * (1 - kx) + tex[jy, jx] * kx) * ky)
                alpha = c[..., 3] * a1 * cov / 4
                add = np.stack([c[..., 0] * r1 * alpha, c[..., 1] * g1 * alpha, c[..., 2] * b1 * alpha, alpha], axis=-1)
                part[t - y0:b - y0, l - x0:r_ - x0] += add
            if overlaps:
                layer = part + layer * (1 - part[..., 3:4])
        px = np.clip(layer * 255 + .5, 0, 255).astype(np.uint8)
        h, w_ = px.shape[:2]
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w_, h)
        buf = np.frombuffer(surf.get_data(), np.uint8).reshape(h, surf.get_stride())
        buf[:, :w_ * 4] = px[..., [2, 1, 0, 3]].reshape(h, -1)
        surf.mark_dirty()
        ctx.save()
        ctx.identity_matrix()
        ctx.set_operator(blend)
        ctx.set_source_surface(surf, x0, y0)
        ctx.get_source().set_filter(cairo.FILTER_NEAREST)
        ctx.paint()
        ctx.restore()

    @staticmethod
    def clip_to(ctx, quads):
        """Bounding box of the quads (+2 screen px) as clip: keeps cairo's temporary layers small."""
        m = 2 * max(1e-6, math.hypot(*ctx.device_to_user_distance(1, 0)))
        xs, ys = [p[0] for q in quads for p in q], [p[1] for q in quads for p in q]
        ctx.rectangle(min(xs) - m, min(ys) - m, max(xs) - min(xs) + 2 * m, max(ys) - min(ys) + 2 * m)
        ctx.clip()

    @staticmethod
    def fill_quads(ctx, quads, inner, inner_a, outer, outer_a, blend, overlaps=False):
        """Untextured quads as anti-aliased paths, each as the client's two triangles (0,1,3) and (0,3,2).
        Disjoint pieces are summed in a layer, so shared edges leave no seam; overlapping pieces are blended one
        by one, as the client does (a see-through shape gets darker where it overlaps itself)."""
        def source(p0, p1, p2, p3):
            if inner == outer and abs(inner_a - outer_a) < 1e-6:
                return cairo.SolidPattern(*outer, outer_a)
            # colour runs across the band: gradient along the normal of the outer (or inner) edge
            a, b = (p1, p3) if math.dist(p1, p3) >= math.dist(p0, p2) else (p0, p2)
            ex, ey = b[0] - a[0], b[1] - a[1]
            ln = math.hypot(ex, ey) or 1.0
            nx, ny = -ey / ln, ex / ln
            mi, mo = ((p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2), ((p1[0] + p3[0]) / 2, (p1[1] + p3[1]) / 2)
            d = (mo[0] - mi[0]) * nx + (mo[1] - mi[1]) * ny
            if abs(d) < 1e-9:
                return cairo.SolidPattern(*[(i + o) / 2 for i, o in zip(inner, outer)], (inner_a + outer_a) / 2)
            gr = cairo.LinearGradient(mo[0] - d * nx, mo[1] - d * ny, mo[0], mo[1])
            gr.add_color_stop_rgba(0, *inner, inner_a)
            gr.add_color_stop_rgba(1, *outer, outer_a)
            return gr

        Renderer.clip_to(ctx, quads)
        if not overlaps:
            ctx.push_group()
        ctx.set_operator(blend if overlaps else cairo.OPERATOR_ADD)
        for q in quads:
            p0, p1, p2, p3 = q
            ctx.set_source(source(*q))
            for tri in ((p0, p1, p3), (p0, p3, p2)):
                ctx.move_to(*tri[0]); ctx.line_to(*tri[1]); ctx.line_to(*tri[2]); ctx.close_path()
                ctx.fill()
        if not overlaps:
            ctx.pop_group_to_source()
            ctx.set_operator(blend)
            ctx.paint()

    # -------------------------------------------------- text (UITextStyle / UIText / bitmap fonts)
    def text_of(self, n):
        txt = self.r(n, 'Text')
        if txt is None:
            txt = n.get('LocalText')
            if txt is None:
                txt = n.get('Text') or ('' if n.tag == 'Button' else n.text.strip())
            txt = unescape_value(txt or '')
        return self.localize(txt)

    def localize(self, txt):
        """String-table ids ('@ui_spacehud:shield', '[@ui_spacehud:shield]', '@space/x:key') ->
        scenario 'strings' entry, else the real .stf entry (--strings string/en), else a readable
        form of the key (reported, so nobody mistakes it for the real text)."""
        def rep(m):
            key = f'{m.group(1)}:{m.group(2)}'.lower()
            if key in self.strings:
                return self.strings[key]
            if self.stf is not None:
                v = self.stf.lookup(m.group(1), m.group(2))
                if v is not None:
                    return v
            self.unresolved_strings.add(key)
            return m.group(2).replace('_', ' ').capitalize()
        return re.sub(r'\[?@([A-Za-z0-9_/]+):([A-Za-z0-9_]+)\]?', rep, txt)

    def font_for(self, logical):
        """-> (bitmap TextStyle node or None, px size, bold)"""
        logical = (logical or 'default_12')
        if logical.startswith('/'):
            ts, size = font_by_path(self.tree, logical)
            if ts is not None:
                return (ts if any(c.tag == 'FontCharacter' for c in ts.children) else None), size, False
        fixed, size = resolve_font(self.faces, self.avail, logical)
        face = logical.lower().rpartition('_')[0]
        bold = 'bold' in (fixed or face)
        if size is None:
            m = re.search(r'(\d+)$', logical)
            size = int(m.group(1)) if m else 12
        ts = self.tree.resolve(f'/Fonts.{fixed}_{size}') if fixed else None
        if ts is None and fixed:
            # UITextStyleManager loads font/<face>_<size>.inc (listed in Fonts_<locale>) into a /Fonts namespace
            ts = self._font_files.get((fixed, size), 0)
            if ts == 0:
                ts = None
                fp = os.path.join(self.tree.folder, 'font', f'{fixed}_{size}.inc')
                if os.path.exists(fp):
                    try:
                        from uiinc import UIFile
                        ts = next((r for r in UIFile.load(fp).roots if r.tag == 'TextStyle'), None)
                    except Exception:  # noqa: BLE001
                        ts = None
                self._font_files[(fixed, size)] = ts
        if ts is not None and ts.tag == 'TextStyle' and any(c.tag == 'FontCharacter' for c in ts.children):
            return ts, size, bold
        self.font_report.add(f'{fixed or logical}_{size}')
        return None, size, bold

    def glyphs(self, ts):
        g = self._glyphs.get(id(ts))
        if g is None:
            g = {}
            for c in ts.children:
                if c.tag == 'FontCharacter':
                    try:
                        g[int(c.get('Code'))] = (c.get('SourceFile'), ints(c.get('SourceRect'), 4),
                                                 int(flt(c.get('Advance'), 0)), int(flt(c.get('AdvancePre'), 0)))
                    except (TypeError, ValueError):
                        pass
            self._glyphs[id(ts)] = g
        return g

    @staticmethod
    def parse_markup(txt, default_rgb, palette):
        """Split text into lines of (text, rgb) runs, honouring \\#RRGGBB, \\#. and \\#p<entry> codes."""
        lines, cur, run, rgb = [], [], [], default_rgb
        i = 0
        while i < len(txt):
            ch = txt[i]
            if ch == '\\' and i + 1 < len(txt):
                nx = txt[i + 1]
                if nx == '#':
                    if run:
                        cur.append((''.join(run), rgb)); run = []
                    rest = txt[i + 2:]
                    m = re.match(r'[0-9A-Fa-f]{6}', rest)
                    if rest.startswith('.'):
                        rgb, i = default_rgb, i + 3
                        continue
                    if rest.startswith('p'):
                        m2 = re.match(r'p(\S*) ?', rest)
                        c = palette.get(m2.group(1).lower())
                        rgb = color(c, rgb) if c else rgb
                        i += 2 + m2.end()
                        continue
                    if m:
                        rgb = color('#' + m.group(0))
                        i += 8
                        continue
                if nx in '>^%@':
                    m = re.match(r'[-\d.]*', txt[i + 2:])
                    i += 2 + m.end()
                    continue
            if ch == '\r':
                i += 1
                continue
            if ch == '\n':
                if run:
                    cur.append((''.join(run), rgb)); run = []
                lines.append(cur); cur = []
                i += 1
                continue
            run.append(ch)
            i += 1
        if run:
            cur.append((''.join(run), rgb))
        lines.append(cur)
        return lines

    def _run_width(self, ctx, ts, text):
        if ts is not None:
            gl = self.glyphs(ts)
            return sum(gl.get(ord(c), gl.get(32, (None, None, 0, 0)))[2] for c in text)
        return ctx.text_extents(text)[4]

    def _set_fallback_font(self, ctx, px, bold):
        ctx.select_font_face('DejaVu Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        ctx.set_font_size(px * 0.86)

    def text_extent(self, n):
        """(width, height) of a Text widget's content, for Composite packing."""
        txt = self.text_of(n)
        ts, px, bold = self.font_for(n.get('Font'))
        surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
        ctx = cairo.Context(surf)
        self._set_fallback_font(ctx, px, bold)
        lines = self.parse_markup(txt, (1, 1, 1), self.palette)
        lead = int(flt(ts.get('Leading'), px * 1.3)) if ts is not None else int(round(px * 1.3))
        w = max((sum(self._run_width(ctx, ts, t) for t, _ in ln) for ln in lines), default=0)
        m = ints(n.get('Margin'), 4) or [0, 0, 0, 0]
        return int(w) + m[0] + m[2], lead * len(lines) + m[1] + m[3]

    def _adv(self, ctx, ts, ch):
        if ts is not None:
            gl = self.glyphs(ts)
            g = gl.get(ord(ch))
            return g[2] if g else 0          # GetCharacter() == 0 -> skipped by the engine
        return ctx.text_extents(ch)[4] if ch != ' ' else ctx.text_extents('a a')[4] - ctx.text_extents('aa')[4]

    def wrap_lines(self, ctx, ts, lines, width, max_lines=-1, truncate=True):
        """Port of UITextStyle::GetWrappedTextInfo + ellipsis truncation.
        lines: hard lines of (text, rgb) runs -> visual lines of (text, rgb) runs."""
        out = []
        wrap_w = width if width and width > 0 else 16384
        if max_lines == 1:
            wrap_w = 16384
        for hard in lines:
            chars = [(c, rgb) for t, rgb in hard for c in t]
            start, i = 0, 0
            lw, brk = 0.0, None
            while i < len(chars):
                ww = 16384 if (max_lines > 0 and len(out) + 1 >= max_lines) else wrap_w
                c = chars[i][0]
                adv = self._adv(ctx, ts, c)
                if lw > 0 and adv + lw > ww:
                    if brk is not None and brk >= start:
                        end, i = brk + 1, brk + 1
                    else:
                        end = i
                    # the client leaves the space it broke at out of the line's width (matters for centring)
                    out.append(chars[start:end - 1 if chars[end - 1][0] == ' ' and brk is not None else end])
                    start, lw, brk = i, 0.0, None
                    if max_lines > 0 and len(out) >= max_lines:
                        break
                    continue
                lw += adv
                if c in ' -,;':
                    brk = i
                i += 1
            if max_lines > 0 and len(out) >= max_lines:
                break
            out.append(chars[start:])
        if max_lines > 0:
            out = out[:max_lines]
        # truncate with '...' (TruncateElipsis, default on)
        res = []
        for ln in out:
            if truncate and width and width > 0:
                tot = sum(self._adv(ctx, ts, c) for c, _ in ln)
                if tot > width:
                    ell = self._adv(ctx, ts, '.') * 3
                    acc, cut = 0.0, []
                    for c, rgb in ln:
                        a_ = self._adv(ctx, ts, c)
                        if acc + a_ > width - ell:
                            break
                        cut.append((c, rgb))
                        acc += a_
                    rgb0 = ln[len(cut)][1] if len(cut) < len(ln) else (ln[-1][1] if ln else (1, 1, 1))
                    ln = cut + [('.', rgb0)] * 3
            runs = []
            for c, rgb in ln:
                if runs and runs[-1][1] == rgb:
                    runs[-1] = (runs[-1][0] + c, rgb)
                else:
                    runs.append((c, rgb))
            res.append(runs)
        return res

    def render_text(self, ctx, txt, logical_font, base_rgb, op, box, align='left', valign='top', shadow=False,
                    max_lines=-1, truncate=True, wrap=True):
        """Draw text in box=(x,y,w,h): word-wrapped to the box width like UIText, MaxLines, '...' truncation,
        lines aligned like UITextStyle::RenderText."""
        if not txt:
            return
        ts, px, bold = self.font_for(logical_font)
        self._set_fallback_font(ctx, px, bold)
        hard = self.parse_markup(txt, base_rgb, self.palette)
        bx, by, bw, bh = box
        lines = self.wrap_lines(ctx, ts, hard, bw if wrap else 0, max_lines, truncate)
        lead = int(flt(ts.get('Leading'), px * 1.3)) if ts is not None else int(round(px * 1.3))
        total = lead * len(lines)
        y = by if valign == 'top' else by + (bh - total) / 2 if valign == 'center' else by + bh - total
        fe = ctx.font_extents()
        for ln in lines:
            w = sum(self._adv(ctx, ts, c) for t, _ in ln for c in t)
            x = bx if align == 'left' else bx + (bw - w) / 2 if align == 'center' else bx + bw - w
            passes = ([((0, 0, 0), 1, 1)] if shadow else []) + [(None, 0, 0)]
            for shade_col, dx, dy in passes:
                px_ = x
                for t, rgb in ln:
                    c = shade_col or rgb
                    if ts is not None:
                        gl = self.glyphs(ts)
                        for ch in t:
                            gg = gl.get(ord(ch))
                            if gg is None:
                                continue
                            src, rect, adv, pre = gg
                            if rect and src:
                                gw = abs(rect[2] - rect[0])
                                r2 = [rect[0], rect[1], rect[2], rect[1] + lead] if abs(rect[3] - rect[1]) > lead else rect
                                self.blit(ctx, '', src, r2, px_ + pre + dx, y + dy, gw, abs(r2[3] - r2[1]), c, op * (0.9 if shade_col else 1))
                            px_ += adv
                    else:
                        ctx.set_source_rgba(*c, op * (0.9 if shade_col else 1))
                        ctx.move_to(px_ + dx, y + (lead - (fe[0] + fe[1])) / 2 + fe[0] + dy)
                        ctx.show_text(t)
                        px_ += sum(self._adv(ctx, None, ch) for ch in t)
            y += lead

    def draw_text(self, ctx, n, g, rgb, op):
        txt = self.text_of(n)
        if not txt:
            return
        tc = self.col(n, 'TextColor')
        col = tuple(rgb[i] * tc[i] for i in range(3))
        m = ints(n.get('Margin'), 4) or [0, 0, 0, 0]
        al = (n.get('TextAlignment') or 'Left').lower()
        va = (n.get('TextAlignmentVertical') or 'Top').lower()
        if boolv(n.get('TextCapital'), False):
            txt = txt.upper()
        shadow = False
        if boolv(n.get('DropShadow'), True):
            if self.text_shadow == 'on' or not boolv(n.get('DropShadowAutoDetect'), True):
                shadow = True
            elif self.text_shadow == 'auto':
                ts, _, _ = self.font_for(n.get('Font'))
                shadow = ts is not None and boolv(ts.get('DropShadowsEnabled'), False)
        ctx.save()
        if self._rotated:      # glyphs are drawn with BltFromNoScaleOrRotate: upright, at the unrotated place
            ctx.identity_matrix()
            ctx.scale(self.scale, self.scale)
            ctx.translate(g['ax'], g['ay'])
        else:
            ctx.rectangle(m[0], m[1], g['w'] - m[0] - m[2], g['h'] - m[1] - m[3])
            ctx.clip()
        self.render_text(ctx, txt, n.get('Font'), col, op, (m[0], m[1], g['w'] - m[0] - m[2], g['h'] - m[1] - m[3]),
                         al, va, shadow, max_lines=int(flt(n.get('MaxLines'), -1)),
                         truncate=boolv(n.get('TruncateElipsis'), True))
        ctx.restore()

    def draw_button(self, ctx, n, g, rgb, op):
        """UIButton::Render (normal state): background (done by draw_background via the ButtonStyle
        RStyleDefault), icon at native size, then text."""
        st = self.resolve(n.get('Style'), n)
        st = st if st is not None and st.tag == 'ButtonStyle' else None
        icon = self.resolve(n.get('Icon'), n) if n.get('Icon') else None
        if icon is not None and icon.tag == 'ImageStyle':
            sh, tx = split_resource(icon.get('Source'))
            rect = ints(icon.get('SourceRect'), 4)
            m = ints(n.get('IconMargin'), 4) or [0, 0, 0, 0]
            aw, ah = g['w'] - m[0] - m[2], g['h'] - m[1] - m[3]
            iw, ih = (abs(rect[2] - rect[0]), abs(rect[3] - rect[1])) if rect else (aw, ah)
            if iw and ih:
                shrink, stretch = boolv(n.get('IconShrink'), False), boolv(n.get('IconStretch'), False)
                f = 1.0
                if iw > aw and shrink:
                    f = aw / iw
                elif iw < aw and stretch:
                    f = aw / iw
                if ih > ah:
                    f = min(f, ah / ih) if shrink else min(f, 1.0)
                elif ih < ah and stretch:
                    f = min(f, ah / ih)
                w_, h_ = int(iw * f), int(ih * f)
                mn = ints(n.get('IconMinSize'), 2) or [0, 0]
                mx = ints(n.get('IconMaxSize'), 2) or [16384, 16384]
                w_, h_ = min(mx[0], max(mn[0], w_)), min(mx[1], max(mn[1], h_))
                y = m[1] + (ah - h_) // 2
                al = (n.get('IconAlignment') or 'Left').lower()
                x = m[0] if al == 'left' else m[0] + (aw - w_) // 2 if al == 'center' else g['w'] - m[2] - w_
                ic = self.col(n, 'IconColor')
                sc = self.col(st, 'NormalIconColor') if st is not None else (1, 1, 1)
                self.blit(ctx, sh, tx, rect, x, y, w_, h_, tuple(rgb[i] * ic[i] * sc[i] for i in range(3)), op)
        txt = self.text_of(n)
        if txt and st is not None:
            tm = ints(st.get('NormalTextMargin'), 4) or [0, 0, 0, 0]
            tc = self.col(st, 'NormalTextColor')
            if boolv(n.get('TextCapital'), False) or boolv(st.get('TextCapital'), False):
                txt = txt.upper()
            self.render_text(ctx, txt, st.get('NormalTextStyle') or 'default_12', tuple(rgb[i] * tc[i] for i in range(3)),
                             op, (tm[0], tm[1], g['w'] - tm[0] - tm[2], g['h'] - tm[1] - tm[3]),
                             (st.get('TextAlignment') or 'Left').lower(), (st.get('TextAlignmentVertical') or 'Top').lower())

    # -------------------------------------------------- whole frame
    def render(self, target_paths, bg=None, outline=False):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.W, self.H)
        ctx = cairo.Context(surf)
        self.paint_bg(ctx, bg)
        for fn in self.engine_overlays:      # 3D-pass overlays (brackets...): under the UI, screen pixels
            ctx.save()
            fn(ctx)
            ctx.restore()
        ctx.scale(self.scale, self.scale)
        root = self.tree.root
        for tp in target_paths:
            t = self.tree.resolve(tp)
            if t is None:
                self.report.append(f'target not found: {tp}')
                continue
            # set up ancestor transforms (ancestors assumed unrotated) and opacity/colour chain
            chain = []
            p = self.wparent(t)
            while p is not None and p is not root:
                chain.append(p)
                p = self.wparent(p)
            chain.reverse()
            rgb, op = (1, 1, 1), self.hud_opacity
            ctx.save()
            self._clip, self._rotated = None, False
            for a in chain:
                g = self.layout(a)
                if not self.enter_clip(ctx, g):
                    self.report.append(f'note: {self.tree.full_path(a)} lies outside its parent, so {tp} is not drawn')
                    break
                self.pack_children(a)
                self.apply_clip(ctx, g)
                ctx.translate(g['x'], g['y'])
                own = self.col(a, 'Color')
                rgb = tuple(rgb[i] * own[i] for i in range(3))
                op = self.opacity_of(a, op)
                if not self.visible(a):
                    self.report.append(f'note: ancestor {self.tree.full_path(a)} is Visible=false in the file '
                                       f'(the client may show it at runtime); drawn anyway')
            else:
                self.draw(ctx, t, rgb, op, force=True)
            ctx.restore()
        if outline:
            ctx.identity_matrix()
            ctx.set_line_width(1)
            ctx.select_font_face('DejaVu Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            ctx.set_font_size(11)
            for path, tag, (x, y, w, h) in self.drawn:
                ctx.set_source_rgba(1, 0, 1, 0.7)
                ctx.rectangle(x + .5, y + .5, w, h)
                ctx.stroke()
                ctx.set_source_rgba(1, .6, 1, 0.9)
                ctx.move_to(x + 2, y + 11)
                ctx.show_text(path.rsplit('.', 1)[-1])
        return surf

    def paint_bg(self, ctx, bg):
        if bg and os.path.exists(bg):
            im = Image.open(bg).convert('RGB').resize((self.W, self.H))
            arr = np.asarray(im)
            s2 = cairo.ImageSurface(cairo.FORMAT_RGB24, self.W, self.H)
            buf = np.frombuffer(s2.get_data(), np.uint8).reshape(self.H, s2.get_stride())
            px = np.zeros((self.H, self.W, 4), np.uint8)
            px[..., 0], px[..., 1], px[..., 2] = arr[..., 2], arr[..., 1], arr[..., 0]
            buf[:, :self.W * 4] = px.reshape(self.H, -1)
            s2.mark_dirty()
            ctx.set_source_surface(s2)
            ctx.paint()
        elif bg == 'checker':
            ctx.set_source_rgb(.16, .16, .18)
            ctx.paint()
            ctx.set_source_rgb(.21, .21, .23)
            for yy in range(0, self.H, 16):
                for xx in range((yy // 16 % 2) * 16, self.W, 32):
                    ctx.rectangle(xx, yy, 16, 16)
            ctx.fill()
        else:
            c = color(bg or '#0B0E14')
            ctx.set_source_rgb(*c)
            ctx.paint()


# ---------------------------------------------------------------- runtime simulation (from the C++ mediators)

BLIP_COLORS = {   # CuiGameColorManager defaults (C++). A server's client may override them.
    'default': '#FFFFFF', 'npc': '#FFFFFF', 'ally': '#FFFFFF', 'player': '#00CCDD',
    'group': '#00FF00', 'groupleader': '#FF44CC', 'attackable': '#FFDD00', 'neutral': '#FFDD00',
    'canattackyou': '#FF0000', 'enemy': '#FF0000', 'faction': '#AA00FF', 'factionnpc': '#EEAAFF',
    'corpse': '#BBBBBB', 'target': '#0044FF', 'combattarget': '#FFAA00', 'intendedtarget': '#00FF00',
    'miningasteroiddynamic': '#AAFFAA', 'miningasteroidstatic': '#44FF44', 'asteroid': '#44FF44',
    'assist': '#808080', 'wasdeclared': '#44FF44', 'willbedeclared': '#AAFFAA', 'turrettarget': '#BBBBBB',
}


class Sim:
    def __init__(self, R: Renderer, sc: dict):
        self.R, self.sc, self.t = R, sc, R.tree
        self.station_icon = None
        self.reticle_image = None
        self.gauges = []

    def lk(self, page, key):
        n, _ = lookup(self.t, page, key)
        return n

    def run(self):
        R, sc = self.R, self.sc
        R.set_palette(sc.get('palette', 'Alpha_Blue'), space=sc.get('space_palette', True))
        R.text_shadow = sc.get('text_shadow', 'auto')
        R.strings = {k.lower().lstrip('@'): v for k, v in (sc.get('strings') or {}).items()}
        hud = self.t.resolve('/HudSpace')
        if hud is not None:
            self.before_copy(hud)
        for p, rect in (sc.get('place') or {}).items():
            n = self.t.resolve(p)
            if n is not None:
                R.place[id(n)] = rect
        R.relayout()
        if hud is not None:
            self.reticle(hud)
            self.radar(hud)
            self.alltargets(hud)
            self.selection_boxes(hud)
            self.engine_overlays()
        for p, v in (sc.get('visible') or {}).items():
            n = self.t.resolve(p)
            if n is not None:
                R.set_rt(n, Visible=bool(v))
        for p, v in (sc.get('text') or {}).items():
            n = self.t.resolve(p)
            if n is not None:
                R.set_rt(n, Text=str(v))
        for p, kv in (sc.get('set') or {}).items():
            n = self.t.resolve(p)
            if n is not None:
                R.set_rt(n, **kv)
        R.relayout()
        if hud is not None:
            self.events(hud)

    def before_copy(self, hud):
        """What happens to the page in the file before the player sees a copy of it (SwgCuiHud::internalCreateFreshHud):
        ForcePackChildren packs every page, hidden ones too, so size scripts run, with everything they show. The copy
        takes over the result, an Ellipse's own floats with 2 decimals. 'Visible' is taken over too: what is shown
        already does not run its OnShow again."""
        R = self.R
        nodes = [n for n in hud.iter() if R.is_widget(n)]

        def pack(p):                    # a page packs all its children, then each of them packs its own
            kids = [c for c in p.named_children() if R.is_widget(c)]
            for n in kids:
                if n.get('OnSizeChanged') and 'size' not in R.rt.get(id(n), {}):
                    g = R.layout(n)
                    if [g['w'], g['h']] != R.authored(n)[1]:
                        R.run_event(n, 'OnSizeChanged')
            for n in kids:
                pack(n)
        pack(hud)
        R.relayout()
        self.copied = {id(n): (R.visible(n), [R.layout(n)['w'], R.layout(n)['h']]) for n in nodes}
        self.collapsed = []
        for n in nodes:
            own = R.rt.get(id(n), {})
            if n.tag != 'Ellipse' or not any(k in own for k in R.ELLIPSE_FLOATS):
                continue
            arc = [flt(R.ell(n, k, d)) for k, d in (('ArcBegin', 0.0), ('ArcEnd', 1.0))]
            R.set_rt(n, **{k: round2(flt(own[k])) for k in R.ELLIPSE_FLOATS if k in own})
            now = [flt(R.ell(n, k, d)) for k, d in (('ArcBegin', 0.0), ('ArcEnd', 1.0))]
            if arc[0] != arc[1] and now[0] == now[1]:
                self.collapsed.append((n, arc, now))

    def events(self, hud):
        """Run the scripts the client would have run on the copy: OnShow/OnHide of everything whose visibility the
        scenario changed, OnSizeChanged of everything with another size than when it was copied, and of the two
        widgets code always hides before it shows them: the chosen reticle (all reticles are hidden first,
        SwgCuiShipReticle::enableReticle) and the radar's station icon (on every update). Scripts that packing
        starts again before every drawing run here twice, and once more whenever the page is drawn."""
        R = self.R
        nodes = [n for n in hud.iter() if R.is_widget(n)]
        for n in nodes:
            if n.get('OnSizeChanged') and 'size' not in R.rt.get(id(n), {}):
                g = R.layout(n)
                if [g['w'], g['h']] != self.copied[id(n)][1]:
                    R.run_event(n, 'OnSizeChanged')
        changed = [(n, R.r(n, 'Visible')) for n in nodes
                   if R.r(n, 'Visible') is not None and R.r(n, 'Visible') != self.copied[id(n)][0]]
        for n, now in changed:
            if n is not self.reticle_image:
                R.run_event(n, 'OnShow' if now else 'OnHide')
        if self.reticle_image is not None:
            if boolv(self.reticle_image.get('Visible'), True):
                R.run_event(self.reticle_image, 'OnHide')
            R.run_event(self.reticle_image, 'OnShow')
        if self.station_icon is not None:
            R.run_event(self.station_icon, 'OnHide')
            R.run_event(self.station_icon, 'OnShow')
        for args in self.gauges:           # a script may have given a gauge finer angles: tick and overdrive follow it
            self.arc_gauge(*args, moved=True)
        R.relayout()
        # 'history': earlier states of the ship, each drawn some times, for scripts that remember something;
        # 'drawings': how often the last state is drawn before the picture
        ship = self.sc.get('ship', {})
        reticle = self.lk(hud, 'ShipReticle')
        states = [({**ship, **h}, int(h.get('drawings', 30))) for h in self.sc.get('history') or []]
        for state, times in states + [(ship, max(2, int(self.sc.get('drawings', 2))))]:
            if states and reticle is not None:
                self.fill_gauges(reticle, state)
            for _ in range(times):
                self.drawing(hud, shown=True)      # code shows the HUD page itself
                for args in self.gauges:
                    self.arc_gauge(*args, moved=True)
        for n, arc, now in self.collapsed:
            if R.ell(n, 'ArcBegin', 0.0) == R.ell(n, 'ArcEnd', 1.0):
                R.report.append(f'note: {self.t.full_path(n)}: a script set {arc[0]:g} -> {arc[1]:g} before the client copied the '
                                f'HUD, and the copy has {now[0]:.2f} -> {now[1]:.2f}: nothing is drawn. Set the angles in an '
                                f'OnShow that only runs on the copy (format.md 8e, "What runs before the copy")')

    def drawing(self, n, shown=False):
        """The packing part of drawing a page, in the client's order."""
        if shown or self.R.visible(n):
            self.R.pack_children(n)
            for c in reversed(n.named_children()):
                if self.R.is_widget(c):
                    self.drawing(c)

    # ---- SwgCuiShipReticle + CuiArcGauge
    def reticle(self, hud):
        R, sc = self.R, self.sc
        page = self.lk(hud, 'ShipReticle')
        if page is None:
            return
        cx, cy = sc.get('screen_center', [R.W / 2, R.H / 2])
        R.set_rt(page, center_at=(round(cx / R.scale), round(cy / R.scale)))   # SetLocation(screenCenter, true)
        idx = sc.get('reticle', 0)
        ret = self.lk(page, 'Reticles')
        if ret is not None:
            imgs = [c for c in ret.named_children() if R.schema.isa(c.tag, 'TUIImage')]
            if imgs:
                k = max(0, min(int(idx), len(imgs) - 1))
                for i, im in enumerate(imgs):
                    R.set_rt(im, Visible=(i == k))
                self.reticle_image = imgs[k]
        self.fill_gauges(page, sc.get('ship', {}))

    def fill_gauges(self, page, ship):
        """SwgCuiShipReticle::update: what the three CuiArcGuage show for this state of the ship."""
        R = self.R
        self.gauges = []
        sm = ship.get('speed_max', 100.0)
        self.arc_gauge(self.lk(page, 'SpeedGauge'), ship.get('speed', 0.6) * sm, sm,
                       ship.get('throttle', 0.75) * sm, mult=10.0)
        cm = ship.get('capacitor_max', 1000.0)
        cap = ship.get('capacitor', 0.85) * cm
        self.arc_gauge(self.lk(page, 'WeaponGauge'), cap, cm, cap)
        bm = ship.get('booster_max', 1000.0)
        bg = self.lk(page, 'BoosterGauge')
        if bg is not None:
            R.set_rt(bg, Visible=bool(ship.get('booster_installed', True)))
        b = ship.get('booster', 0.5) * bm
        self.arc_gauge(bg, b, bm, b)

    def arc_gauge(self, page, cur, mx, tick, mult=1.0, moved=False):
        """CuiArcGuage::updateGauges. moved=True: only give tick and overdrive the gauge's present angles."""
        if page is None:
            return
        R = self.R
        if moved:
            g, od, tk = (self.lk(page, k) for k in ('ArcGauge', 'ArcGaugeOverdrive', 'ArcTick'))
            if g is None or (R.r(g, 'ArcBegin') is None and R.r(g, 'ArcEnd') is None):
                return
            ab, ae = R.ell(g, 'ArcBegin', 0.0), R.ell(g, 'ArcEnd', 1.0)
            if od is not None and cur > mx:
                R.set_rt(od, ArcBegin=ae, ArcEnd=ab)
            if tk is not None:
                t0 = ab + (ae - ab) * (tick / max(cur, mx) if max(cur, mx) > 1e-5 else 0)
                R.set_rt(tk, ArcBegin=t0 - 0.0075, ArcEnd=t0 + 0.0075)
            return
        self.gauges.append((page, cur, mx, tick, mult))
        g = self.lk(page, 'ArcGauge')
        od = self.lk(page, 'ArcGaugeOverdrive')
        tk = self.lk(page, 'ArcTick')
        tx = self.lk(page, 'Text')
        R.set_rt(page, Visible=R.r(page, 'Visible', True) if R.r(page, 'Visible') is not None else True)
        rmax, rcur, over = mx, cur, 0.0
        if cur > mx:
            over, rmax, rcur = cur - mx, cur, mx
        if g is not None:
            ab, ae = R.ell(g, 'ArcBegin', 0.0), R.ell(g, 'ArcEnd', 1.0)
            pct = min(1.0, max(0.0, rcur / rmax if rmax > 1e-5 else 0)) + 0.005
            R.set_rt(g, Percent=pct)
            if od is not None:
                if over > 0:
                    R.set_rt(od, Visible=True, Percent=1 - pct, ArcBegin=ae, ArcEnd=ab)
                else:
                    R.set_rt(od, Visible=False)
            if tk is not None:
                tp = tick / rmax if rmax > 1e-5 else 0
                t0 = ab + (ae - ab) * tp
                R.set_rt(tk, Visible=True, ArcBegin=t0 - 0.0075, ArcEnd=t0 + 0.0075)
        if tx is not None:
            R.set_rt(tx, Text=str(int(cur * mult)))

    # ---- SwgCuiSpaceRadar + SwgCuiSpaceRadarSpherical(2)
    def radar(self, hud):
        R, sc = self.R, self.sc
        page = self.lk(hud, 'RadarPage')
        if page is None:
            return
        R.set_rt(page, Visible=True)
        types = self.lk(page, 'RadarTypes')
        active = None
        if types is not None:
            pages = [c for c in types.named_children() if c.tag == 'Page']
            want = sc.get('radar', 0)
            # the client only builds mediators for known names, in file order
            known = [p for p in pages if p.name.lower() in ('radarspherical', 'radarspherical2', 'radarplanar')]
            if sc.get('radar_unknown_pages_too'):
                known = pages
            if isinstance(want, str):
                active = next((p for p in pages if p.name.lower() == want.lower()), None)
            elif known:
                active = known[max(0, min(int(want), len(known) - 1))]
            for p in pages:
                R.set_rt(p, Visible=(p is active))
        # setStationIcon: the page is shown, all its children are hidden, then one icon is shown
        st_page = self.lk(page, 'stations')
        if st_page is not None:
            R.set_rt(st_page, Visible=True)
            for c in st_page.named_children():
                if R.is_widget(c):
                    R.set_rt(c, Visible=False)
            self.station_icon = self.lk(page, str(sc.get('station', 'pilot')).lower() + 'Station')
            if self.station_icon is not None:
                R.set_rt(self.station_icon, Visible=True)
        pos = sc.get('position', [0, 0, 0])
        for key, val in (('textLong', pos[0]), ('textHeight', pos[1]), ('textLat', pos[2]),
                         ('RangeIndicator', sc.get('radar_range', 4096))):
            n = self.lk(page, key)
            if n is not None:
                R.set_rt(n, Text=str(int(val)))
        if active is None:
            return
        ship = sc.get('ship', {})
        for key, v in (('shieldsFrontLeft', ship.get('shield_front', 1.0)), ('shieldsFrontRight', ship.get('shield_front', 1.0)),
                       ('shieldsBackLeft', ship.get('shield_back', 1.0)), ('shieldsBackRight', ship.get('shield_back', 1.0)),
                       ('armorFrontLeft', ship.get('armor_front', 1.0)), ('armorFrontRight', ship.get('armor_front', 1.0)),
                       ('armorBackLeft', ship.get('armor_back', 1.0)), ('armorBackRight', ship.get('armor_back', 1.0))):
            n = self.lk(active, key)
            if n is not None:      # updateEllipseVector: hidden at 0
                R.set_rt(n, Percent=max(0.0, min(1.0, v)), Visible=v > 0)
        # spherical2 extras
        for key, v in (('speedCurrent', ship.get('speed', 0.6)), ('speedBoost', ship.get('booster', 0.5)),
                       ('weaponCurrent', ship.get('capacitor', 0.85))):
            n = self.lk(active, key)
            if n is not None:
                R.set_rt(n, Percent=v)
        # 'square' is forced square and centred every time the size changes
        sq = self.lk(active, 'square')
        if sq is not None:
            par = self.R.wparent(sq)
            R.relayout()
            pg = R.layout(par)
            m = min(pg['w'], pg['h'])
            R.set_rt(sq, size=(m, m), center=True)
            R.relayout()
        if active.name.lower() == 'radarplanar':
            self.planar_blips(active)
        else:
            self.blips(active)

    def planar_blips(self, active):
        """SwgCuiSpaceRadarPlanar::updateBlipFor. Every object in radar range gets a clone of blipHead
        (authored look: NO faction colouring in this radar) and of blipTail (a 1-px-wide height line),
        projected through a fixed view tilted yaw 30 deg + pitch 30 deg. The clones live in a UIGBuffer
        appended to the page, so they draw UNDER the page's art, sorted by height (higher on top)."""
        R, sc = self.R, self.sc
        head, tail = self.lk(active, 'blipHead'), self.lk(active, 'blipTail')
        if head is None and tail is None:
            return
        rng = float(sc.get('radar_range', 4096))
        a = math.radians(30.0)
        C, S = math.cos(a), math.sin(a)
        Y = [[C, 0, S], [0, 1, 0], [-S, 0, C]]
        P = [[1, 0, 0], [0, C, -S], [0, S, C]]
        M = [[sum(Y[i][k] * P[k][j] for k in range(3)) for j in range(3)] for i in range(3)]

        def p2l(v):          # rotate_p2l = M^T v
            return [sum(M[k][i] * v[k] for k in range(3)) for i in range(3)]

        def view(v, W, H):   # getViewOffset
            return (int(W * 0.5 * (v[0] / rng + 1.0)), int(2 * H * 0.5 - H * 0.5 * (v[1] / rng + 1.0)))

        contacts = [c for c in (sc.get('contacts') or []) if not c.get('waypoint')]
        if sc.get('planar_include_self', True):
            contacts = contacts + [{'pos': [0, 0, 0]}]

        def draw(ctx, rgb, op):
            g = R.layout(active)
            W, H = g['w'], g['h']
            items = []
            for c in contacts:
                x, y, z = c.get('pos', [0, 0, 100])
                if math.sqrt(x * x + y * y + z * z) > rng:
                    continue
                hp = view(p2l([x, y, z]), W, H)
                gp = view(p2l([x, 0.0, z]), W, H)
                items.append((y, hp, gp))
            for y, hp, gp in sorted(items, key=lambda it: it[0]):
                hw = 0
                if head is not None:
                    hg = R.layout(head)
                    hw = hg['w'] // 2
                    R.set_rt(head, loc=[hp[0], hp[1]])
                    R.geom.pop(id(head), None)
                    R.draw(ctx, head, rgb, op, force=True)
                if tail is not None:
                    above = y >= 0
                    top = hp if above else gp
                    R.set_rt(tail, loc=[top[0] + hw, top[1]], size=[1, abs(gp[1] - hp[1])])
                    R.geom.pop(id(tail), None)
                    R.draw(ctx, tail, rgb, op, force=True)
            for nd in (head, tail):
                if nd is not None:
                    R.rt.get(id(nd), {}).pop('loc', None)
                    R.rt.get(id(nd), {}).pop('size', None)
                    R.geom.pop(id(nd), None)
                    R.set_rt(nd, Visible=False)

        for nd in (head, tail):
            if nd is not None:
                R.set_rt(nd, Visible=False)
        R.under.setdefault(id(active), []).append(draw)

    def blips(self, active):
        R, sc = self.R, self.sc
        contacts = sc.get('contacts') or []
        blip = self.lk(active, 'blipDefault')
        if blip is None:
            return
        holder = R.wparent(blip)            # the 'blips' page: hidden; the BlipPane takes its rect + packing
        imgs = {k: self.lk(active, k) for k in ('blipDefault', 'blipCorpse', 'blipWaypoint', 'blipStructure', 'blipBracket', 'blipGroup')}
        rng = float(sc.get('radar_range', 4096))
        # BlipPane::Render sets the opacity itself: the opacity of the pages around it does not count.
        # radarSpherical: hudOpacity of the client's config file (default 1), radarSpherical2: 0.8
        contact_op = 0.8 if active.name.lower() == 'radarspherical2' else 1.0

        def draw(ctx, rgb, op):
            op = contact_op
            g = R.layout(holder)
            W, H = g['w'], g['h']
            ctx.save()
            ctx.rectangle(g['x'], g['y'], W, H)
            ctx.clip()
            ctx.translate(g['x'], g['y'])
            for c in contacts:
                x, y, z = c.get('pos', [0, 0, 100])
                d = math.sqrt(x * x + y * y + z * z) or 1e-6
                if d > rng and not c.get('waypoint'):
                    continue
                # convertToWidgetSpace
                rs = math.acos(max(-1, min(1, z / d))) / math.pi if d > z else 1.0
                if d <= z:
                    rs = 0.0 if abs(d - z) < 1e-6 else rs
                zd = math.hypot(x, y)
                rx, ry = W * 0.45, H * 0.45
                px, py = rx, ry
                if zd > 1e-9:
                    px = x / zd * rs * rx
                    py = y / zd * rs * ry
                    # radarRadius.approximateMagnitude() - 15: only reached on panes under about 97 units
                    cone = max(rx, ry) + min(rx, ry) * 11.0 / 32.0 - 15.0
                    disp = math.hypot(px, py)
                    if disp >= cone and disp > 1e-9:
                        px, py = cone * px / disp, cone * py / disp
                py = -py
                kind = c.get('type', 'enemy').lower().replace('_', '')
                col = color(c.get('color') or BLIP_COLORS.get(kind, '#FFFFFF'))
                large = bool(c.get('capital'))
                img = imgs['blipStructure'] if large else imgs['blipCorpse'] if kind == 'corpse' else \
                    imgs['blipGroup'] if c.get('lookat_group') else imgs['blipDefault']
                scale_ = max(0.0, min(1.0, d / rng))

                def one(im, colr, bracket=False):
                    if im is None:
                        return
                    w = 7.0 + (3.0 - 7.0) * scale_
                    w *= (2 if c.get('waypoint') else 1) * (2 if bracket else 1)
                    w = int(w)
                    if c.get('firing'):
                        t_ = getattr(R, 'anim_t', None)
                        on = c.get('blink_on', True) if t_ is None else int(t_ / 0.2) % 2 == 0
                        w *= 2 if on else 1
                    w = max(3, min(19, w))
                    if large:
                        w *= 2
                    bx = int(px) + trunc_div(W - w, 2)
                    by = int(py) + trunc_div(H - w, 2)
                    tint = color(im.get('BackgroundTint'))
                    sh, tx, rect = R.image_source(im)
                    dw, dh = w, w
                    if im.get('OnSizeChanged') or im.get('MinimumSize') or im.get('MaximumSize'):
                        # blip.SetSize(w, w): clamped, then its OnSizeChanged script runs
                        R.set_rt(im, size=(-1, -1))
                        R.relayout()
                        R.set_size(im, w, w)
                        dw, dh = R.r(im, 'size')
                        R.layout(holder)
                    ox, oy = R.image_offset(im, dw, dh)
                    R.blit(ctx, sh, tx, rect, bx + ox, by + oy, dw, dh, tuple(colr[i] * tint[i] for i in range(3)), op)
                if c.get('targeted'):
                    one(imgs['blipBracket'], color(BLIP_COLORS['combattarget'] if c.get('mission_critical') else BLIP_COLORS['target']), True)
                one(img, col)
            ctx.restore()
        R.slot_draw[id(holder)] = draw

    # ---- SwgCuiAllTargetsSpace
    def alltargets(self, hud):
        """SwgCuiAllTargets(Space)::update: the whole page is centred on the screen centre (the
        reticle point) every frame, so Center()ed arrows orbit the reticle."""
        R, sc = self.R, self.sc
        page = self.lk(hud, 'AllTargets')
        if page is None:
            return
        cx, cy = sc.get('screen_center', [R.W / 2, R.H / 2])
        par = R.wparent(page)
        R.relayout()
        pg0 = R.layout(par)
        R.set_rt(page, center_at=(round(cx / R.scale - pg0['ax']), round(cy / R.scale - pg0['ay'])))
        R.relayout()
        # templates the client hides at start-up and only shows as duplicates
        for key in ('sampleArrow', 'sampleReticle', 'sampleStatus', 'sampleWaypointArrow', 'textDamageSample',
                    'DamageDirectionArrow', 'virtualJoystick', 'targetLeadIndicator', 'targetLeadIndicatorOutOfRange',
                    'waypointIndicator', 'sampleTargetArrow'):
            n = self.lk(page, key)
            if n is not None:
                R.set_rt(n, Visible=False)

        def copies(sample, specs):
            """Draw duplicated, Center()ed, rotated copies of a template page."""
            def draw(ctx, rgb, op, sample=sample, specs=specs):
                for spec in specs:
                    for k in [id(x) for x in sample.iter()]:
                        R.geom.pop(k, None)
                    R.set_rt(sample, Visible=True, Rotation=float(spec['rot']), center=True, **spec.get('extra', {}))
                    R.run_event(sample, 'OnShow')
                    R.draw(ctx, sample, rgb, op)
                R.set_rt(sample, Visible=False)
                for k in [id(x) for x in sample.iter()]:
                    R.geom.pop(k, None)
            R.extra.setdefault(id(page), []).append(draw)

        arrows = sc.get('damage_arrows') or []
        sample = self.lk(page, 'DamageDirectionArrow')
        if sample is not None and arrows:
            copies(sample, [{'rot': a} for a in arrows])
        # base class: arrowTarget / arrowCombat duplicated from sampleArrow. arrowTarget only exists with the
        # client option drawTargetArrow (off by default); files with sampleTargetArrow use that page instead
        samp = self.lk(page, 'sampleArrow')
        own_arrow = self.lk(page, 'sampleTargetArrow')
        specs = []
        h = R.authored(samp)[1][1] if samp is not None else 0
        cols = sc.get('arrow_colors', {})
        if samp is not None and own_arrow is None and sc.get('target_arrow') is not None:
            specs.append({'rot': sc['target_arrow'], 'extra': {'size': (h, h), 'Color': cols.get('target', BLIP_COLORS['target'])}})
        if samp is not None and sc.get('combat_arrow') is not None:
            hh = h * 3 // 2
            specs.append({'rot': sc['combat_arrow'], 'extra': {'size': (hh, hh), 'Color': cols.get('combat', BLIP_COLORS['combattarget'])}})
        if specs:
            copies(samp, specs)
        if own_arrow is not None and sc.get('target_arrow') is not None:
            R.set_rt(own_arrow, Visible=True, Rotation=float(sc['target_arrow']), center=True)
        lead = sc.get('lead_indicator')
        if lead is not None:
            key = 'targetLeadIndicatorOutOfRange' if sc.get('lead_out_of_range') else 'targetLeadIndicator'
            n = self.lk(page, key)
            if n is None:
                R.report.append(f'note: this file has no {key}, so no lead marker is drawn')
            else:
                pg = R.layout(page)
                kw = {'Color': sc['lead_color']} if sc.get('lead_color') else {}
                # the client rounds the projected point to whole units
                R.set_rt(n, Visible=True, center_at=(math.floor(lead[0] / R.scale + 0.5) - pg['ax'],
                                                     math.floor(lead[1] / R.scale + 0.5) - pg['ay']), **kw)
        # turret targets: one copy of sampleArrow per gunner target (T_turretTarget colour, squared)
        if samp is not None and sc.get('turret_arrows'):
            copies(samp, [{'rot': r_, 'extra': {'size': (h, h), 'Color': cols.get('turret', BLIP_COLORS['turrettarget'])}}
                          for r_ in sc['turret_arrows']])
        # waypoint indicators: copies centred on each waypoint's projected screen position
        wps = sc.get('waypoints') or []
        wsamp = self.lk(page, 'waypointIndicator')
        if wsamp is not None and wps:
            tdist = wsamp.get_child('textDistance') if hasattr(wsamp, 'get_child') else None

            def draw_wp(ctx, rgb, op, wsamp=wsamp, wps=wps, tdist=tdist):
                pg = R.layout(page)
                for w in wps:
                    sx_, sy_ = w.get('screen', [R.W / 2, R.H / 2])
                    for k in [id(x) for x in wsamp.iter()]:
                        R.geom.pop(k, None)
                    R.set_rt(wsamp, Visible=True, Color=w.get('color', '#FFFFFF'),
                             center_at=(sx_ / R.scale - pg['ax'], sy_ / R.scale - pg['ay']))
                    if tdist is not None:
                        R.set_rt(tdist, Text=f"{int(w.get('distance', 0))}m")
                    R.run_event(wsamp, 'OnShow')
                    R.draw(ctx, wsamp, rgb, op)
                R.set_rt(wsamp, Visible=False)
                for k in [id(x) for x in wsamp.iter()]:
                    R.geom.pop(k, None)
            R.extra.setdefault(id(page), []).append(draw_wp)

    def selection_boxes(self, hud):
        """SwgCuiHud: the template is hidden and copied; its direct children get Opacity 1. The box under the cursor
        ('hover') has a page colour, which tints pictures but no ellipse. In the boxes around ships code sets Color on
        the page and on everything in it."""
        R, sc = self.R, self.sc
        box = self.lk(hud, 'selectionBoxPage')
        if box is None:
            return
        parts = [c for c in box.iter() if c is not box and R.is_widget(c)]
        R.set_rt(box, Visible=False)
        for c in box.named_children():
            if R.is_widget(c):
                R.set_rt(c, Opacity='1.00')
        specs = sc.get('selection_boxes') or []

        def draw(ctx, rgb, op):
            pg = R.layout(R.wparent(box))
            mn = ints(box.get('MinimumSize'), 2) or [0, 0]
            for s in specs:
                x, y, w, h = [v / R.scale for v in s['screen']]
                kind = s.get('kind', 'hover').lower()
                col = s.get('color') or ('#00FF44' if kind == 'hover' else BLIP_COLORS.get(kind, BLIP_COLORS['combattarget']))
                R.set_rt(box, Visible=True, Color=col, loc=(int(x - pg['ax']), int(y - pg['ay'])),
                         size=(max(mn[0], int(w)), max(mn[1], int(h))))
                if kind != 'hover':
                    for c in parts:
                        R.set_rt(c, Color=col)
                R.relayout()
                R.draw(ctx, box, rgb, op)
                for c in parts:
                    R.rt[id(c)].pop('Color', None) if id(c) in R.rt else None
            R.set_rt(box, Visible=False)
            R.relayout()
        if specs:
            R.slot_draw[id(box)] = draw

    # ---- engine overlays (clientGame SpaceTargetBracketOverlay, missile acquisition circle)
    BRACKET_COLORS = {'enemy': (255, 0, 0), 'critical_enemy': (255, 128, 0), 'critical': (0, 255, 255),
                      'groupleader': (160, 0, 160), 'group': (0, 255, 0), 'other': (0, 0, 255),
                      'comm': (255, 255, 255), 'component': (255, 255, 0)}

    def engine_overlays(self):
        R, sc = self.R, self.sc
        brs = sc.get('brackets') or []
        mac = sc.get('missile_acquisition')
        if not brs and not mac:
            return

        def rgb_of(spec):
            c = spec.get('color')
            if c:
                c = c.lstrip('#')
                return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
            return self.BRACKET_COLORS.get(spec.get('kind', 'enemy'), (255, 0, 0))

        def draw(ctx):
            ctx.set_line_width(1)
            ctx.set_antialias(cairo.ANTIALIAS_NONE)
            for b in brs:
                x, y = b['screen']
                r = min(100.0, max(10.0, float(b.get('radius', 30))))
                col = rgb_of(b)
                if b.get('selected'):
                    k = float(b.get('white_mix', 0.0))
                    col = tuple(c + (255 - c) * k for c in col)
                a = 192 / 255.0
                arm = r * 0.33
                ctx.set_source_rgba(col[0] / 255, col[1] / 255, col[2] / 255, a)
                for sx_, sy_ in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                    cx_, cy_ = x + sx_ * r, y + sy_ * r
                    ctx.move_to(cx_ + .5, cy_ + .5); ctx.line_to(cx_ - sx_ * arm + .5, cy_ + .5)
                    ctx.move_to(cx_ + .5, cy_ + .5); ctx.line_to(cx_ + .5, cy_ - sy_ * arm + .5)
                ctx.stroke()
                if b.get('selected'):
                    ss = min(20.0, max(10.0, r * 0.33))
                    dark = tuple(max(0, c - 64) / 255 for c in col)
                    ctx.set_antialias(cairo.ANTIALIAS_DEFAULT)
                    ctx.set_source_rgba(*dark, a)
                    for sx_, sy_ in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                        cx_, cy_ = x + sx_ * r, y + sy_ * r
                        ctx.move_to(cx_, cy_)
                        ctx.line_to(cx_ + sx_ * ss, cy_ + sy_ * ss / 2)
                        ctx.line_to(cx_ + sx_ * ss / 2, cy_ + sy_ * ss)
                        ctx.close_path()
                    ctx.fill()
                    ctx.set_antialias(cairo.ANTIALIAS_NONE)
            if mac:
                st = mac.get('state', 'locked') if isinstance(mac, dict) else str(mac)
                rad = float(mac.get('radius', 120)) if isinstance(mac, dict) else 120.0
                cx_, cy_ = sc.get('screen_center', [R.W / 2, R.H / 2])
                ctx.set_antialias(cairo.ANTIALIAS_DEFAULT)
                col = {'locked': (0, 1, 0), 'acquiring': (1, 1, 0)}.get(st, (1, 0, 0))
                ctx.set_source_rgba(*col, 1)
                for rr in ([rad, rad - 8] if st == 'locked' else [rad]):
                    ctx.new_sub_path()
                    ctx.arc(cx_, cy_, rr, 0, 2 * math.pi)
                ctx.stroke()
        R.engine_overlays.append(draw)
        R.report.append('engine overlays drawn for context (brackets / missile circle): not from any .inc')


# ---------------------------------------------------------------- effectors over time (UIManager ticks at 60 Hz)

class Animator:
    """Steps effectors like the engine, one step per 1/60 s tick:
    Color/Opacity/Rotation (UIColorEffector/UIOpacityEffector/UIRotationEffector::Effect),
    Location/Size (Speed = pixels per second per axis, accumulated per tick, toward TargetLocation/TargetSize),
    and deformers: DeformerWave (clock = real seconds) and DeformerRotate (clock = 1.8x real seconds,
    because UIDeformerRotate adds ticks*0.03). Also drives code-side blinking and the missile-lock warning."""

    def __init__(self, R: 'Renderer', sc: dict):
        self.R, self.sc, self.t = R, sc, R.tree
        self.runs = []          # (widget, effector, start_seconds)
        self.missile = None
        for e in sc.get('effectors') or []:
            w, ef = self.t.resolve(e['target']), self.t.resolve(e['effector'])
            if w is None or ef is None:
                R.report.append(f"effector run skipped: {e}")
                continue
            self.runs.append((w, ef, float(e.get('start', 0.0))))
        if sc.get('shield_overcharge'):
            hud = self.t.resolve('/HudSpace')
            radar = lookup(self.t, hud, 'RadarPage')[0] if hud is not None else None
            types = lookup(self.t, radar, 'RadarTypes')[0] if radar is not None else None
            for pg in (types.named_children() if types is not None else []):
                if R.visible(pg):
                    sp, ef = lookup(self.t, pg, 'shieldPage')[0], lookup(self.t, pg, 'shieldOverDriveEffector')[0]
                    if sp is not None and ef is not None:
                        self.runs.append((sp, ef, 0.0))
        if sc.get('run_show_effectors'):
            for tp in sc.get('targets') or []:
                root = self.t.resolve(tp)
                for n in (root.iter() if root is not None else []):
                    if R.is_widget(n) and R.visible(n):
                        for k in ('OnShowEffector', 'OnEnableEffector'):
                            ef = self.t.resolve(unescape_value(n.get(k) or ''), n) if n.get(k) else None
                            if ef is not None:
                                self.runs.append((n, ef, 0.0))
        ml = sc.get('missile_lock')
        if ml:          # SwgCuiHudSpace::onCreateMissileMessage: show page + execute the wave deformer for 3 s
            hud = self.t.resolve('/HudSpace')
            pg = lookup(self.t, hud, 'missileLockOnYou')[0] if hud is not None else None
            ef = lookup(self.t, hud, 'missileLockOnYouDeformer')[0] if hud is not None else None
            start = float(ml.get('start', 0.0)) if isinstance(ml, dict) else 0.0
            if pg is not None:
                self.missile = (pg, start)
                R.set_rt(pg, Visible=True)
                if ef is not None:
                    self.runs.append((pg, ef, start))
        self.base = {}

    def _prop_for(self, ef):
        if boolv(ef.get('Background'), False):
            return 'BackgroundColor' if ef.tag == 'ColorEffector' else 'BackgroundOpacity'
        if boolv(ef.get('BackgroundTint'), False):
            return 'BackgroundTint'
        if boolv(ef.get('Icon'), False):
            return 'IconColor'
        return 'Color' if ef.tag == 'ColorEffector' else 'Opacity'

    def apply(self, t: float):
        R = self.R
        R.anim_t = t
        R.ui_clock0 = float(self.sc.get('ui_clock', 0.0))
        moved = False
        if self.missile is not None:
            pg, st = self.missile
            R.set_rt(pg, Visible=(st <= t < st + 3.0))      # c_blinkDecaySeconds = 3
        for w, ef, start in self.runs:
            ticks = max(0, int((t - start) * 60))
            if ef.tag in ('DeformerWave', 'DeformerRotate', 'DeformerHUD'):
                if t < start:
                    R.deformers.pop(id(w), None)
                    continue
                dt = ticks / 60.0 * (1.8 if ef.tag == 'DeformerRotate' else 1.0)
                R.deformers[id(w)] = (ef, dt)
                continue
            if ef.tag in ('LocationEffector', 'SizeEffector'):
                is_loc = ef.tag == 'LocationEffector'
                key = (id(w), 'loc' if is_loc else 'size')
                if key not in self.base:
                    g = R.layout(w)
                    self.base[key] = [g['x'], g['y']] if is_loc else [g['w'], g['h']]
                spd = ints(ef.get('Speed'), 2) or [0, 0]
                tgt = ints(ef.get('TargetLocation' if is_loc else 'TargetSize'), 2) or [0, 0]
                cur = list(self.base[key])
                for i in (0, 1):
                    stepped = int(math.floor(ticks / 60.0 * spd[i] + 1e-6)) if spd[i] > 0 else 0
                    d = tgt[i] - cur[i]
                    cur[i] = cur[i] + (min(d, stepped) if d > 0 else max(d, -stepped))
                R.set_rt(w, **({'loc': cur} if is_loc else {'size': cur}))
                moved = True
                continue
            prop = self._prop_for(ef)
            cycling = boolv(ef.get('Cycling'), False)
            phase2 = w.get('UIColorEffectorCycle') is not None   # editor-saved cycle state
            if ef.tag == 'ColorEffector':
                step = int(255 * flt(ef.get('Speed'), 0) / 60)
                if step <= 0:
                    continue
                key = (id(w), prop)
                if key not in self.base:
                    self.base[key] = R.col(w, prop)
                cur = [int(round(c * 255)) for c in self.base[key]]
                t1 = [int(round(c * 255)) for c in R.col(ef, 'TargetColor')]
                t2 = [int(round(c * 255)) for c in R.col(ef, 'TargetColor2', (0, 0, 0))]
                tgt = t2 if phase2 else t1
                for _ in range(ticks):
                    done = True
                    for i in range(3):
                        if cur[i] < tgt[i]:
                            cur[i] = min(tgt[i], cur[i] + step)
                        elif cur[i] > tgt[i]:
                            cur[i] = max(tgt[i], cur[i] - step)
                        done &= cur[i] == tgt[i]
                    if done:
                        if not cycling:
                            break
                        tgt = t1 if tgt is t2 else t2
                R.set_rt(w, **{prop: '#%02X%02X%02X' % tuple(cur)})
            elif ef.tag == 'OpacityEffector':
                step = flt(ef.get('Speed'), 0) / 60
                if step <= 0:
                    continue
                key = (id(w), prop)
                if key not in self.base:
                    self.base[key] = flt(R.r(w, prop, w.get(prop)), 1.0 if prop == 'Opacity' else 0.0)
                cur = self.base[key]
                o1, o2 = flt(ef.get('TargetOpacity'), 0.0), flt(ef.get('TargetOpacity2'), 0.0)
                tgt = o2 if phase2 else o1
                for _ in range(ticks):
                    cur = min(tgt, cur + step) if cur < tgt else max(tgt, cur - step)
                    if cur == tgt:
                        if not cycling:
                            break
                        tgt = o1 if tgt == o2 else o2
                R.set_rt(w, **{prop: cur})
            elif ef.tag == 'RotationEffector':
                period = flt(ef.get('Period'), 0)
                if period <= 0:
                    continue
                key = (id(w), 'Rotation')
                if key not in self.base:
                    self.base[key] = flt(w.get('Rotation'), 0)
                rot = (self.base[key] + ticks / (period * 60)) % 1.0
                if not cycling:
                    target = flt(ef.get('Target'), 0)
                    if ticks / (period * 60) >= ((target - self.base[key]) % 1.0):
                        rot = target
                R.set_rt(w, Rotation=rot)
        if moved:
            R.relayout()


# ---------------------------------------------------------------- CLI

def report_at(R, surf, px, py):
    """What is drawn at a screen pixel: elements whose rectangle contains it, topmost (drawn last) first."""
    from index import line_of
    hits = [(i, path, tag, r) for i, (path, tag, r) in enumerate(R.drawn)
            if r[2] > 0 and r[3] > 0 and r[0] <= px < r[0] + r[2] and r[1] <= py < r[1] + r[3]]
    try:
        buf = np.frombuffer(surf.get_data(), np.uint8).reshape(surf.get_height(), surf.get_stride() // 4, 4)
        b, g, rr, al = buf[int(py), int(px)]
        pix = f'#{rr:02X}{g:02X}{b:02X}'
    except (IndexError, ValueError):
        pix = '?'
    print(f'at ({px:.0f},{py:.0f}) [rendered pixel {pix}]')

    def in_ring(n, r):
        # Ellipse: inside the band between inner and outer radius and inside the drawn (Percent) arc?
        cx, cy, rx, ry = r[0] + r[2] / 2, r[1] + r[3] / 2, r[2] / 2, r[3] / 2
        if rx <= 0 or ry <= 0:
            return False
        dn = math.hypot((px - cx) / rx, (py - cy) / ry)
        k = R.scale / max(1e-6, min(rx, ry))
        th = flt(R.r(n, 'Thickness', n.get('Thickness')), 0.0)
        tho = flt(R.r(n, 'ThicknessOuter', n.get('ThicknessOuter')), 0.0)
        inner = 1 - th * k if th > 0 else 0.0
        outer = 1 - tho * k
        if not (inner - 0.02 <= dn <= outer + 0.02):
            return False
        a0 = flt(R.r(n, 'ArcBegin', n.get('ArcBegin')), 0.0)
        a1 = flt(R.r(n, 'ArcEnd', n.get('ArcEnd')), 1.0)
        pc = flt(R.r(n, 'Percent', n.get('Percent')), 1.0)
        a1 = a0 + (a1 - a0) * max(0.0, min(1.0, pc))
        ang = (math.atan2((py - cy) / ry, (px - cx) / rx) / (2 * math.pi)) % 1.0
        lo, hi = min(a0, a1), max(a0, a1)
        if hi - lo >= 1:
            return True
        return any(lo <= ang + kk <= hi for kk in (-2, -1, 0, 1, 2))

    painted, containers, seen = [], [], set()
    for i, path, tag, r in sorted(hits, key=lambda h: -h[0]):
        if path in seen:
            continue
        seen.add(path)
        n = R.tree.resolve(path)
        if n is None:
            continue
        has_bg = flt(R.r(n, 'BackgroundOpacity', n.get('BackgroundOpacity')), 0.0) > 0
        if tag == 'Ellipse' and not in_ring(n, r):
            continue
        (painted if (tag not in ('Page', 'Composite', 'VolumePage') or has_bg) else containers).append((path, tag, r, n))
    for title, lst in (('drawn here, topmost first', painted), ('inside (containers)', containers)):
        if not lst:
            continue
        print(f' {title}:')
        for path, tag, r, n in lst:
            where = f'{os.path.basename(n.file.path)}:{line_of(n)}' if n.file is not None else ''
            extra = []
            for k in ('SourceResource', 'Style', 'RStyleDefault', 'PalColor', 'PalText', 'Font'):
                if n.get(k):
                    extra.append(f'{k}={n.get(k)}')
            print(f'  {tag:10} {path}  {where}  rect {int(r[0])},{int(r[1])},{int(r[2])}x{int(r[3])}  {" ".join(extra)}')
    if not painted:
        print('  nothing painted by the rendered UI here (engine overlay such as ship brackets, the 3D scene, '
              'or an element not rendered: try --target /HudSpace)')


def remove_old_output(path, *inputs):
    """Delete the previous picture first, so that a failed run cannot leave a stale one to be looked at."""
    if os.path.isfile(path) and path.lower().endswith(('.png', '.gif', '.jpg', '.jpeg', '.webp')) and \
            os.path.abspath(path) not in [os.path.abspath(i) for i in inputs if i]:
        os.remove(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ui', required=True)
    ap.add_argument('--tex', action='append', default=[], help='folder(s) with textures (.dds/.png), searched recursively')
    ap.add_argument('--edited', action='append', default=[], help='NAME=PATH: use an edited file instead of the original')
    ap.add_argument('--scenario', help='JSON with screen, scale, ship state, contacts... (default: '
                    'references/default.scenario.json; see references/space_hud.md)')
    ap.add_argument('--target', action='append', help='absolute UI path(s) to draw, default /HudSpace.ShipReticle + /HudSpace.radar')
    ap.add_argument('--screen', default=None, help='WxH, default from scenario or 1920x1080')
    ap.add_argument('--scale', type=float, default=None, help='UI scale (screen px per UI unit)')
    ap.add_argument('--bg', default=None, help='background: image path, #RRGGBB or checker')
    ap.add_argument('--crop', default=None, help="'auto' (union of drawn widgets) or x,y,w,h in screen px")
    ap.add_argument('--zoom', type=float, default=1.0, help='enlarge the output (after crop)')
    ap.add_argument('--outline', action='store_true', help='draw widget rectangles + names')
    ap.add_argument('--at', action='append', default=[],
                    help='X,Y screen pixel: list every element drawn there, topmost first (repeatable)')
    ap.add_argument('--no-placeholders', action='store_true', help='skip widgets whose texture is missing instead of hatching them')
    ap.add_argument('--strings', action='append', default=[],
                    help="string table folder, e.g. <client>/string/en (repeatable); resolves @table:key texts")
    ap.add_argument('--palette', help="palette name (default from scenario or Alpha_Blue; 'none' = use Color attributes)")
    ap.add_argument('--animate', type=float, help='seconds to animate (effectors, blinking blips); writes a GIF')
    ap.add_argument('--fps', type=int, default=20)
    ap.add_argument('--compare', help='screenshot to compare against (same resolution as --screen)')
    ap.add_argument('--compare-mode', default='blend', choices=['blend', 'split', 'side', 'diff'],
                    help='blend 50/50, split (screenshot left / render right), side by side, or absolute diff')
    ap.add_argument('--rects', help='write every drawn widget screen rectangle to this JSON')
    ap.add_argument('-o', '--out', required=True)
    a = ap.parse_args()
    remove_old_output(a.out if not a.animate or a.out.lower().endswith('.gif') else os.path.splitext(a.out)[0] + '.gif',
                      a.compare)

    sc = json.load(open(a.scenario or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'references', 'default.scenario.json')))
    if a.palette:
        sc['palette'] = None if a.palette.lower() == 'none' else a.palette
    screen = a.screen or sc.get('screen') or '1920x1080'
    if isinstance(screen, str):
        screen = [int(v) for v in screen.lower().split('x')]
    scale = a.scale or sc.get('scale', 1.0)
    overrides = {}
    for e in a.edited:
        k, v = e.split('=', 1) if '=' in e else (os.path.basename(e), e)
        overrides[k.lower()] = os.path.abspath(v)
    tree = UITree.load_root(a.ui, overrides=overrides)
    R = Renderer(tree, Textures(a.tex), tuple(screen), scale, sc.get('hud_opacity', 1.0))
    str_dirs = list(a.strings) + list(sc.get('string_dirs') or [])
    if not str_dirs:
        for cand in (os.path.join(a.ui, '..', 'string', 'en'), os.path.join(a.ui, 'string', 'en')):
            if os.path.isdir(cand):
                str_dirs.append(cand)
    if str_dirs:
        R.stf = StringTables(str_dirs)
    R.no_placeholders = a.no_placeholders
    Sim(R, sc).run()
    targets = a.target or sc.get('targets') or ['/HudSpace.ShipReticle', '/HudSpace.radar']
    sc.setdefault('targets', targets)
    bg = a.bg or sc.get('background')
    if a.compare:
        bg = '#000000'

    def frame():
        R.drawn = []
        surf = R.render(targets, bg=bg, outline=a.outline)
        for spec in a.at:
            px, py = [float(v) for v in spec.split(',')]
            report_at(R, surf, px, py)
        buf = np.frombuffer(surf.get_data(), np.uint8).reshape(R.H, surf.get_stride())[:, :R.W * 4].reshape(R.H, R.W, 4)
        return Image.fromarray(np.stack([buf[..., 2], buf[..., 1], buf[..., 0]], axis=-1).copy())

    def cropbox():
        crop = a.crop or sc.get('crop')
        if crop == 'auto' and R.drawn:
            rs = [r[2] for r in R.drawn if r[2][2] > 0 and r[2][3] > 0]
            return (max(0, min(r[0] for r in rs) - 12), max(0, min(r[1] for r in rs) - 12),
                    min(R.W, max(r[0] + r[2] for r in rs) + 12), min(R.H, max(r[1] + r[3] for r in rs) + 12))
        if crop and crop != 'auto':
            x, y, w, h = [int(v) for v in (crop.split(',') if isinstance(crop, str) else crop)]
            return (x, y, x + w, y + h)
        return None

    def finish(im, box):
        if a.compare:
            shot = Image.open(a.compare).convert('RGB').resize((R.W, R.H))
            if a.compare_mode == 'blend':
                im = Image.blend(shot, im, 0.5)
            elif a.compare_mode == 'diff':
                from PIL import ImageChops
                im = ImageChops.difference(shot, im)
            elif a.compare_mode == 'split':
                mid = (box[0] + box[2]) // 2 if box else R.W // 2
                out = shot.copy()
                out.paste(im.crop((mid, 0, R.W, R.H)), (mid, 0))
                im = out
            elif a.compare_mode == 'side':
                if box:
                    shot, im = shot.crop(box), im.crop(box)
                    box = None
                s2 = Image.new('RGB', (shot.width * 2 + 8, shot.height), (255, 255, 255))
                s2.paste(shot, (0, 0))
                s2.paste(im, (shot.width + 8, 0))
                im = s2
        if box:
            im = im.crop(box)
        if a.zoom != 1.0:
            im = im.resize((int(im.width * a.zoom), int(im.height * a.zoom)), Image.LANCZOS)
        return im

    if a.animate:
        anim = Animator(R, sc)
        frames, box = [], None
        n = max(1, int(a.animate * a.fps))
        for i in range(n):
            anim.apply(i / a.fps)
            im = frame()
            box = box or cropbox()
            frames.append(finish(im, box))
        out = a.out if a.out.lower().endswith('.gif') else os.path.splitext(a.out)[0] + '.gif'
        frames[0].save(out, save_all=True, append_images=frames[1:], duration=int(1000 / a.fps), loop=0,
                       optimize=False)
        print(f'wrote {out} ({len(frames)} frames, {frames[0].width}x{frames[0].height}); '
              f'{len(anim.runs)} effector run(s)')
        im = frames[0]
    else:
        if sc.get('effectors') or sc.get('shield_overcharge') or sc.get('missile_lock') or sc.get('run_show_effectors'):
            Animator(R, sc).apply(float(sc.get('time', 0.0)))
        im = finish(frame(), cropbox())
        im.save(a.out)
        print(f'wrote {a.out} ({im.width}x{im.height})')
    if a.rects:
        json.dump([{'path': p, 'type': t, 'rect': r} for p, t, r in R.drawn], open(a.rects, 'w'), indent=0)
    for line in dict.fromkeys(R.report):
        print(line)
    if R.palette_name:
        print(f'palette: {R.palette_name}')
    if R.unresolved_strings:
        src = 'not found in --strings tables' if R.stf else 'no --strings folder given'
        print(f'string ids shown as readable keys ({src}): ' + ', '.join(sorted(R.unresolved_strings)[:12]) +
              (' ...' if len(R.unresolved_strings) > 12 else ''))
    if R.tex.missing:
        print('missing textures (drawn as hatched placeholders): ' + ', '.join(sorted(R.tex.missing)))
    if R.font_report:
        print('bitmap fonts not found, DejaVu Sans substituted for: ' + ', '.join(sorted(R.font_report)))


if __name__ == '__main__':
    main()
