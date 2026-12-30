#!/usr/bin/env python3
"""
selftest.py - check the skill's tools. Run it after a change to the skill, and with --ui after a client or UI update.

    selftest.py                                                     built-in synthetic UI, no client files needed
    selftest.py --ui UI_DIR [--tex TEX_DIR] [--shot SCREENSHOT]     a real UI folder
                [--out FOLDER]                                      where to keep the test output

Files      every .inc/.ui parses and round-trips byte-identically; insert/clone/move/delete/diff; string tables
Validator  untouched files report 0 errors; planted defects are caught (CodeData break, texture bounds, ellipse
           rules, booleans, script pitfalls)
Renderer   reticle, radars, arrows, overlays, animation, wrapping; shapes match their exact polygons; see-through
           shapes are even; scripts and scaled blips; --at
Others     index, preview_sheet --highlight, palette match, artgen, calibrate (on --shot, or on a rendered picture)
Exit 1 on any failure.
"""
import argparse
import glob
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
HERE = os.path.dirname(os.path.abspath(__file__))
SC = os.path.join(os.path.dirname(HERE), 'references', 'default.scenario.json')
MINI = os.path.join(HERE, 'testdata', 'mini_ui')
MINI_TEX = os.path.join(HERE, 'testdata', 'tex')
sys.path.insert(0, HERE)
from uiinc import UIFile, UITree  # noqa: E402

RADAR, RETICLE = 'ui_hud_space_radar.inc', 'ui_hud_space_ship_reticle.inc'
SQ = 'radar.pages.radarSpherical.inner.square.'
fails, count = [], [0]


def check(name, ok, detail='', out=''):
    count[0] += 1
    print(f'[{count[0]:2}] {"ok  " if ok else "FAIL"} {name}' + (f': {detail}' if detail else ''))
    if not ok:
        fails.append(name)
        if out:
            print(out[-2500:])


def tool(name, *args):
    r = subprocess.run([sys.executable, os.path.join(HERE, name), *map(str, args)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


# ---------------------------------------------------------------- edits that once went wrong

def edit_tests():
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, 'x.inc')
        shutil.copy(os.path.join(MINI, RADAR), p)
        before = open(p, 'rb').read()
        rc, out = tool('uiinc.py', 'set', p, 'radar', 'LocalText', 'a \u2192 b')
        check('a value the file cannot hold is refused and the file is left alone',
              rc != 0 and open(p, 'rb').read() == before and 'Traceback' not in out, out=out)

        one = "<Page Name='p'><Image Name='a'/><Page Name='q'></Page></Page>"
        f = UIFile(one)
        f.insert_child(f.roots[0], "<Image Name='x'/>", before=f.find('p.q'))
        f.commit()
        g = UIFile("<Page Name='p'>\n\t<Image Name='m'/>\n\t<Page Name='q'><Image Name='a'/></Page>\n</Page>\n")
        g.move_node(g.find('p.m'), g.find('p.q'), g.find('p.q.a'))
        g.commit()
        h = UIFile("<Page Name='p'>\n\t<Image Name='m'/>\n\t<Page Name='q'></Page>\n</Page>\n")
        h.move_node(h.find('p.m'), h.find('p.q'))
        h.commit()
        got = [[n.path() for n in u.iter()] for u in (f, g, h)]
        check('insert and move stay inside the parent when elements share a line',
              got == [['p', 'p.a', 'p.x', 'p.q'], ['p', 'p.q', 'p.q.m', 'p.q.a'], ['p', 'p.q', 'p.q.m']], str(got))

        res = []
        for src in ("<Page Name=p>\n</Page>", "<Page Flag Name='p'/>", "<Page Name='p' Flag/>", "<Page Name='p' Size=1,1/>"):
            f = UIFile(src)
            for k, v in (('Size', '1, 2'), ('Flag', 'a b')):
                f.set_attr(f.roots[0], k, v)
                f.commit()
            r = f.roots[0]
            res.append((r.get('Name'), r.get('Size'), r.get('Flag'), len(r.attrs), r.text.strip()))
        check('attributes without quotes or value can be set and added to', res == [('p', '1, 2', 'a b', 3, '')] * 4, str(res))

        f = UIFile("<Page Name='p'>\n\t<Text Name='t'>x</Text>\n</Page>")
        ok = True
        for text in ('end\\', 'a<b', '\\<', '\\\\'):
            f.set_text(f.find('p.t'), text)
            f.commit()
            ok &= len(f.roots) == 1 and [n.path() for n in f.iter()] == ['p', 'p.t']
        check('text with backslashes and < keeps the elements apart', ok)

        a, b = os.path.join(d, 'a.stf'), os.path.join(d, 'b.stf')
        tool('stf.py', 'new', a, 'k=v')
        tool('stf.py', 'set', a, 'k', '\u00e9 one\\ntwo', '-o', b)
        from stf import StringTable
        text = StringTable.read(b).get('k')
        check('string table: accents survive next to a line break', text == '\u00e9 one\ntwo', ascii(text))

        rc, out = tool('validate.py', '--ui', MINI, p)
        check('validate: a file name that is not in the UI is an error', rc == 1 and 'no file of this name' in out, out=out)
        f = UIFile.load(os.path.join(MINI, RETICLE))
        f.set_attr(next(n for n in f.iter() if n.tag == 'Ellipse'), 'LineSegments', 'x')
        f.save(p)
        rc, out = tool('validate.py', '--ui', MINI, f'{RETICLE}={p}')
        check('validate: a bad LineSegments is reported', rc == 1 and "LineSegments='x' is not a valid" in out, out=out)
    finally:
        shutil.rmtree(d)


# ---------------------------------------------------------------- shapes on the synthetic UI

def ellipse(name, cx, cy, w, h, begin, end, thickness, segs=3, opacity=1.0):
    return (f"<Ellipse\n\tName='{name}'\n\tArcBegin='{begin:.2f}'\n\tArcEnd='{end:.2f}'\n\tCircleSegments='{segs}'\n"
            f"\tColor='#FFFFFF'\n\tInnerRadiusColor='#FFFFFF'\n\tInnerRadiusOpacity='{opacity:.2f}'\n"
            f"\tLocation='{int(cx - w / 2)},{int(cy - h / 2)}'\n\tOpacity='{opacity:.2f}'\n\tSize='{w},{h}'\n"
            f"\tThickness='{thickness:.2f}'\n/>")


def draw_shapes(snippets, scale=6, show=(), percent=1.0, textures=None, colours=False):
    """Red channel (colours=True: all three) of the snippets drawn in a 100x100 page of a HUD, black background.
    show: names of hidden shapes to make visible the way the client does, so that their OnShow runs.
    textures: {name: RGBA array}"""
    import numpy as np
    import render
    d = tempfile.mkdtemp()
    try:
        for f in os.listdir(MINI):
            shutil.copy(os.path.join(MINI, f), d)
        f = UIFile.load(os.path.join(d, 'ui_hud_space.inc'))
        f.insert_child(f.find('HudSpace'), "<Page\n\tName='shape'\n\tSize='100,100'\n>\n" + '\n'.join(snippets) + '\n</Page>')
        f.save(f.path)
        R = render.Renderer(UITree.load_root(d), render.Textures([]), (100 * scale, 100 * scale), float(scale))
        R.tex.cache.update({k: np.asarray(v, dtype=np.float32) / 255 for k, v in (textures or {}).items()})
        for name in show:
            n = R.tree.resolve('/HudSpace.shape.' + name)
            R.set_visible(n, True)
            R.set_rt(n, Percent=percent)
        surf = R.render(['/HudSpace.shape'], bg='#000000')
        a = np.frombuffer(surf.get_data(), np.uint8).reshape(R.H, surf.get_stride() // 4, 4)[:, :R.W]
        return (a[..., [2, 1, 0]] if colours else a[..., 2]).astype(int)
    finally:
        shutil.rmtree(d)


def polygon(points, scale=6):
    import cairocffi as cairo
    import numpy as np
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100 * scale, 100 * scale)
    c = cairo.Context(s)
    c.scale(scale, scale)
    c.set_source_rgb(1, 1, 1)
    c.move_to(*points[0])
    for p in points[1:]:
        c.line_to(*p)
    c.fill()
    return np.frombuffer(s.get_data(), np.uint8).reshape(100 * scale, -1, 4)[..., 2].astype(int)


def triangle(name, cx, cy, x, y, quarter):
    """Right triangle: right angle at (cx,cy), legs x and y. quarter 0 = right+down, 1 = left+down, 2 = left+up, 3 = right+up"""
    return ellipse(name, cx, cy, int(2 * x), int(2 * y), quarter / 4, quarter / 4 + 0.25, min(x, y))


def shape_tests():
    import numpy as np

    def off(a, b):
        return abs(a - b).sum() / 255 / 36          # wrong area in square units
    k = 0.05
    t = 2 * math.pi * k
    a = draw_shapes([ellipse('s', 50, 40, 60, 40, 0.25 - k, 0.25 + k, 3, segs=10)])
    b = polygon([(50 - 30 * math.sin(t), 40 + 20 * math.cos(t)), (50 + 30 * math.sin(t), 40 + 20 * math.cos(t)),
                 (50 + 27 * math.sin(t), 40 + 17 * math.cos(t)), (50 - 27 * math.sin(t), 40 + 17 * math.cos(t))])
    check('shape: straight strip', off(a, b) < 0.05, f'{off(a, b):.3f} square units off')
    a = draw_shapes([triangle('a', 50, 42, 6, 12, 3), triangle('b', 56, 42, 6, 12, 1), triangle('c', 56, 54, 6, 12, 3),
                     triangle('d', 50, 42, 6, 12, 2), triangle('e', 44, 42, 6, 12, 0), triangle('f', 44, 54, 6, 12, 2)])
    b = polygon([(50, 30), (62, 54), (56, 54), (50, 42), (44, 54), (38, 54)])
    check('shape: arrowhead with a notch from six right triangles', off(a, b) < 0.05, f'{off(a, b):.3f} square units off')

    def shades(th):
        v, c = np.unique(draw_shapes([ellipse('l', 50, 50, 8, 60, 0.5 - k, 0.5 + k, th, 10, 0.5),
                                      ellipse('r', 50, 50, 8, 60, k, -k, th, 10, 0.5)]), return_counts=True)
        return [int(x) for x, n in zip(v, c) if x > 0 and n > 250]
    good, bad = shades(4), shades(4.69)
    check('see-through bar: one shade at Thickness = Size/2, a dark line when it is larger',
          len(good) == 1 and len(bad) > 1, f'{good} / {bad}')
    # a texture on an Ellipse: its columns run from the inner to the outer edge, its colours are multiplied with the ring's
    red, grey, blue = (255, 0, 0, 255), (128, 128, 128, 255), (0, 0, 255, 255)
    band = draw_shapes([ellipse('t', 50, 50, 80, 80, 0, 1, 12, 48).replace("\n/>", "\n\tSourceResource='cols'\n/>")
                        .replace("\n\tColor='#FFFFFF'", "\n\tColor='#FFFF80'").replace("InnerRadiusColor='#FFFFFF'", "InnerRadiusColor='#FFFF80'")],
                       textures={'cols': [[red, grey, blue]] * 2}, colours=True)[300]
    got = [tuple(int(v) for v in band[int(6 * (78 + 12 * (i + .5) / 3))]) for i in range(3)]
    want = [(255, 0, 0), (128, 128, 64), (0, 0, 128)]
    check("a textured ring shows the texture's own colours times its Color",
          all(abs(g - w) <= 6 for a, b in zip(got, want) for g, w in zip(a, b)), str(got))


def straight_half(name, cx, cy, width, height, k=0.0005, script=True):
    """One half of a bar with straight ends (shapes.md section 3). Without the script: the shape kept in the file."""
    t, right = width / 2, name == 'r'
    size = round(height / math.sin(2 * math.pi * k) + t)
    size += (size % 2 == 1) != (2 * cy % 2 == 1)
    begin, end = (1 + k, 1 - k) if right else (0.5 - k, 0.5 + k)
    loc = int(cy - size / 2)
    lines = (f'ArcBegin={begin:.4f}\nArcEnd={end:.4f}\nSizeY={size}\nLocationY={loc if loc >= 0 else f"0 - {-loc}"}')
    s = ellipse(name, cx, cy, width, 60, *((0.05, -0.05) if right else (0.45, 0.55)), t, 10)
    return s.replace("\n/>", f"\n\tVisible='false'" + (f"\n\tOnShow='{lines}'" if script else '') + '\n/>')


def spread(a, scale=6):
    """How far the first and the last covered row differ between the columns of a shape, in units."""
    rows = [(c.argmax(), len(c) - c[::-1].argmax()) for c in (a > 127).T if c.any()]
    return max(max(r[i] for r in rows) - min(r[i] for r in rows) for i in (0, 1)) / scale


def straight_bar_tests():
    def bar(script, percent):
        return draw_shapes([straight_half(n, 50, 50, 18, 37, script=script) for n in 'lr'], show='lr', percent=percent)
    plain = spread(bar(False, 1.0))
    good = [spread(bar(True, p)) for p in (1.0, 0.75, 0.5, 0.2)]
    full = bar(True, 1.0)
    want = polygon([(41, 31.5), (59, 31.5), (59, 68.5), (41, 68.5)])
    off = abs(full - want).sum() / 255 / 36
    half = bar(True, 0.5).sum() / full.sum()
    check('shape: wide bar with straight ends by OnShow script', plain > 1 and max(good) <= 0.17 and off < 1 and abs(half - 0.5) < 0.01,
          f'ends differ by {max(good):.2f} units (without the script {plain:.2f}), half full = {half:.3f}')


class PackModel:
    """The client's packing rules for a tree of pages (UIPage::Pack/Render, UIWidget::SetSize/SetVisible), scripts included."""
    def __init__(self, node, parent=None):
        from uiinc import unescape_value

        def two(k, d):
            return [int(v) for v in (node.get(k) or d).split(',')]
        self.name, self.parent = node.name, parent
        self.size, self.loc = two('Size', '0,0'), two('Location', '0,0')
        self.pack = [v.strip().lower() for v in (node.get('PackSize') or 'f,f').split(',')]
        self.vis = (node.get('Visible') or 'true').lower() == 'true'
        self.scripts = {k: unescape_value(node.get(k)) for k in ('OnShow', 'OnHide', 'OnSizeChanged') if node.get(k)}
        self.dirty, self.packing, self.active, self.runs = True, False, set(), 0
        self.page, self.input = node.tag == 'Page', (node.get('GetsInput') or 'true').lower() == 'true'
        self.arc = [float(node.get('ArcBegin') or 0), float(node.get('ArcEnd') or 1)]
        self.seen = list(self.arc)                     # the angles it was last drawn with
        self.top = [int(v) for v in (node.get('MaximumSize') or '16384,16384').split(',')]
        self.more = {'thickness': float(node.get('Thickness') or 1), 'rotation': float(node.get('Rotation') or 0)}
        self.text = unescape_value(node.get('LocalText') or node.get('Text') or '')
        self.kids = [PackModel(c, self) for c in node.named_children() if c.tag in ('Page', 'Image', 'Ellipse', 'Text')]
        self.names = {k.name: k for k in reversed(self.kids)}

    def child(self, name):
        return self.names.get(name)

    def at(self, path):
        w = self
        while w is not None and '.' in path:
            head, path = path.split('.', 1)
            w = w.parent if head == 'parent' else w.child(head)
        return w, path.lower()

    def event(self, e):
        import uiscript
        s = self.scripts.get(e)
        if s and s not in self.active:             # a running script is not started again
            self.active.add(s)
            self.runs += 1
            uiscript.run(s, self.get, self.put)
            self.active.discard(s)

    def get(self, path):
        w, p = self.at(path)
        if w is None:
            return None
        if p in ('sizex', 'sizey'):
            return str(w.size[p == 'sizey'])
        if p in ('arcbegin', 'arcend'):
            return f'{w.arc[p == "arcend"]:.2f}'
        if p in w.more:
            return f'{w.more[p]:.2f}'
        return {'locationx': str(w.loc[0]), 'locationy': str(w.loc[1]), 'visible': str(w.vis).lower(), 'localtext': w.text}.get(p)

    def put(self, path, value):
        w, p = self.at(path)
        if w is None:
            return
        if p == 'visible':
            w.show(value == 'true')
        elif p == 'pack':
            w.do_pack()
        elif p in ('sizex', 'sizey') and not value.strip(' -.0123456789'):
            v = [int(float(value or 0)) if p == 'sizex' else w.size[0], int(float(value or 0)) if p == 'sizey' else w.size[1]]
            w.resize([min(w.top[i], max(0, v[i])) for i in (0, 1)])
        elif value.lstrip('-').replace('.', '', 1).isdigit():
            v = int(float(value))
            if p in w.more:
                w.more[p] = float(value)
            elif p in ('locationx', 'locationy'):
                w.loc[p == 'locationy'] = v        # moving runs no script and marks nothing for packing
            elif p in ('arcbegin', 'arcend'):
                w.arc[p == 'arcend'] = float(value)

    def show(self, on):
        if on != self.vis:
            self.vis = on
            self.event('OnShow' if on else 'OnHide')
            if self.parent is not None:
                self.parent.dirty = True

    def resize(self, size):
        if size != self.size:
            self.size, self.dirty = size, True
            self.event('OnSizeChanged')

    def do_pack(self):
        if self.packing:
            self.dirty = True
            return
        self.packing, self.dirty = True, False
        for k in self.kids:
            k.resize([self.size[i] if k.pack[i] == '1' else k.size[i] for i in (0, 1)])
        self.packing = False

    def force_pack(self):
        """UIPage::ForcePackChildren: at start, at a new resolution, and just before the HUD is copied. Hidden pages too."""
        self.do_pack()
        for k in self.kids:
            if k.page:
                k.force_pack()

    def copied(self):
        """The tree as a fresh copy: an Ellipse's floats with 2 decimals, every page to be packed again."""
        self.arc, self.dirty = [float(f'{v:.2f}') for v in self.arc], True
        for k in self.kids:
            k.copied()

    def search(self):
        """UIPage::GetWidgetFromPoint(point, true), the search for the widget under the mouse, wherever it points."""
        if self.dirty:
            self.do_pack()
        for k in self.kids:
            if k.vis and k.page and k.input:
                k.search()

    def tooltip(self, x, y):
        """UIPage::GetWidgetFromPoint(point, false): the search for a tooltip that UIManager::Render starts after every
        drawing while a mouse cursor is on screen. It ignores GetsInput and stops at the first widget under the cursor."""
        if self.dirty:
            self.do_pack()
        for k in self.kids:
            at = x - k.loc[0], y - k.loc[1]
            if k.vis and 0 <= at[0] <= k.size[0] and 0 <= at[1] <= k.size[1]:
                if k.page:
                    k.tooltip(*at)
                return

    def render(self):
        if self.dirty:
            self.do_pack()
        self.seen = list(self.arc)
        for k in reversed(self.kids):
            if k.vis:
                k.render()


def follow_tests():
    """The page that follows a moved widget (format.md 8e), on the packing model: every drawn frame must be in place."""
    import random

    def wrong_frames(change=None, cursor=False):
        root = PackModel(UIFile.load(os.path.join(MINI, 'ui_hud_space.inc')).find('HudSpace.AllTargets'))
        mark, follow = root.child('targetLeadIndicatorOutOfRange'), root.child('follow')
        run, copy = follow.child('run'), follow.child('copy')
        if change:
            run.scripts['OnSizeChanged'] = run.scripts['OnSizeChanged'].replace(*change)
        rnd, wrong, most = random.Random(3), 0, 0
        mark.show(False)
        for i in range(2000):
            if i % 400 == 399:
                root.resize([rnd.choice((1024, 1280, 1920)), rnd.choice((768, 1080))])
            mark.loc = [rnd.randrange(-40, 1900), rnd.randrange(-40, 1000)]
            if i % 25 == 0:
                mark.show(rnd.random() < 0.8)
            before = run.runs
            root.render()
            if cursor:
                root.tooltip(rnd.randrange(900), rnd.randrange(700))
            most = max(most, run.runs - before)
            wrong += (not (follow.vis and copy.vis and copy.loc == mark.loc)) if mark.vis else follow.vis
        return wrong, most
    good = wrong_frames()
    bad = wrong_frames(('parent.flip.visible=true\nparent.flip.visible=false', 'parent.pack=t'))
    mouse = wrong_frames(cursor=True)
    check('follow script: in place in every frame, also when a cursor on screen makes it run twice; the parent.pack version stops',
          good == (0, 1) and mouse == (0, 2) and bad[0] > 0, f'{good[0]} wrong of 2000 / {mouse} with a cursor / {bad[0]} with parent.pack')


def script_tests():
    import uiscript
    size = {'x': 7, 'y': 7}

    def get(p):
        return str(size[p[-1].lower()]) if p.lower() in ('sizex', 'sizey') else None

    def put(p, v):
        size[p[-1].lower()] = int(float(v))
    s = 'SizeX == SizeY ? SizeX = SizeX * 3\nSizeY = SizeX - 1'
    uiscript.run(s, get, put)
    once = dict(size)
    uiscript.run(s, get, put)
    check('script engine: blip scaler, stable when run twice', once == size == {'x': 21, 'y': 20}, str(size))
    seen = []
    uiscript.run("a = 10 - 3 - 2\n../b.visible = true\n'../c.visible' = true\nd = (1 + 2) * 3",
                 lambda p: None, lambda p, v: seen.append((p, v)))
    check('script engine: right grouping, unquoted path lost, text after ) dropped',
          seen == [('a', '9.00'), ('/', 'true'), ('../c.visible', 'true'), ('d', '3.00')], str(seen))


def strip(name, x0, x1, y0, y1, way):
    """Exact rectangle by formula (shapes.md section 3). way: 'lying', 'down' or 'up' (= where Percent fills to)."""
    lo, hi, near, far = (x0, x1, y0, y1) if way == 'lying' else (y0, y1, x0, x1)
    m = round(lo + hi) / 2                      # middle of the long side, on half units
    long = 8001 if m % 1 else 8000
    # across: a box 40 wide whose outer edge is the whole unit just outside the strip
    edge = math.ceil(far) if way != 'up' else math.floor(near)
    c = edge - 20 if way != 'up' else edge + 20
    t, to = sorted((abs(edge - near), abs(edge - far)), reverse=True)
    r = (long - t - to) / 2

    def a(v):
        return math.asin((v - m) / r) / (2 * math.pi)
    b, e = {'lying': (0.25 - a(hi), 0.25 - a(lo)), 'down': (1 + a(lo), 1 + a(hi)), 'up': (0.5 - a(hi), 0.5 - a(lo))}[way]
    size, loc = ((long, 40), (m - long / 2, c - 20)) if way == 'lying' else ((40, long), (c - 20, m - long / 2))
    return (f"<Ellipse\n\tName='{name}'\n\tArcBegin='0.25'\n\tArcEnd='0.25'\n\tCircleSegments='4'\n\tColor='#FFFFFF'\n"
            f"\tInnerRadiusColor='#FFFFFF'\n\tLocation='{loc[0]:.0f},{loc[1]:.0f}'\n\tOnShow='ArcBegin={b:.8f}\nArcEnd={e:.8f}'\n"
            f"\tSize='{size[0]},{size[1]}'\n\tThickness='{t:.2f}'\n\tThicknessOuter='{to:.2f}'\n\tVisible='false'\n/>")


def strip_tests():
    import numpy as np
    worst, turned = 0.0, []
    for way, r in (('lying', (20.3, 77.85, 41.2, 44.75)), ('down', (30.15, 33.4, 21.7, 70.35)), ('up', (30.15, 33.4, 21.7, 70.35))):
        x0, x1, y0, y1 = r
        a = draw_shapes([strip('s', *r, way)], show=['s'])
        b = polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        worst = max(worst, abs(a - b).sum() / 255 / 36)
        if way != 'lying':
            h = draw_shapes([strip('s', *r, way)], show=['s'], percent=0.25)
            ys = np.nonzero(h.max(axis=1) > 127)[0]
            turned.append((way, round(ys[0] / 6, 1), round(ys[-1] / 6, 1)))
    ok = abs(turned[0][1] - 21.7) < .3 and abs(turned[0][2] - (21.7 + 48.65 / 4)) < .3 and abs(turned[1][2] - 70.35) < .3
    check('shape: exact rectangles at fractional places, fill direction', worst < 0.45 and ok, f'{worst:.2f} square units off, {turned}')


RUN = 'SizeX=3\nparent.flip.visible=true\nparent.flip.visible=false\n'


def life_tests():
    """Pages with scripts through their whole life: pack all, copy with 2 decimals, then play (format.md 8e)."""
    import random
    import render
    exact = 'bar.ArcBegin=0.24983\nbar.ArcEnd=0.25015'

    def mini(change):
        d = tempfile.mkdtemp()
        for x in os.listdir(MINI):
            shutil.copy(os.path.join(MINI, x), d)
        change(d)
        return d

    def bar_in(place):
        def change(d):
            f = UIFile.load(os.path.join(d, 'ui_hud_space.inc'))
            at = 'HudSpace.AllTargets.follow'
            f.insert_child(f.find(at + '.copy'), "<Ellipse\n\tName='bar'\n\tArcBegin='0.24'\n\tArcEnd='0.26'\n\tColor='#FF00FF'\n"
                                                 "\tInnerRadiusColor='#FF00FF'\n\tLocation='-3988,-7985'\n\tSize='8000,8000'\n\tThickness='4.00'\n/>")
            f.commit()
            f.set_attr(f.find(at + '.copy' if place == 'copy' else at), 'OnShow', exact if place == 'copy' else exact.replace('bar.', 'copy.bar.'))
            f.save(f.path)
        return change
    seen = {}
    for place in ('copy', 'frame'):
        d = mini(bar_in(place))
        R = render.Renderer(UITree.load_root(d), render.Textures([]), (1920, 1080), 1.0)
        render.Sim(R, {**json.load(open(SC)), 'lead_indicator': [700, 300], 'lead_out_of_range': True}).run()
        n = R.tree.resolve('/HudSpace.AllTargets.follow.copy.bar')
        shown = R.ell(n, 'ArcEnd', 1) - R.ell(n, 'ArcBegin', 0)
        # the same page on the packing model
        root = PackModel(UIFile.load(os.path.join(d, 'ui_hud_space.inc')).find('HudSpace.AllTargets'))
        root.force_pack()
        root.copied()
        mark, rnd, bad = root.child('targetLeadIndicatorOutOfRange'), random.Random(5), 0
        mark.show(False)
        bar = root.child('follow').child('copy').child('bar')
        for i in range(500):
            if i % 100 == 99:
                root.resize([rnd.choice((1024, 1280, 1920)), 768])
                root.force_pack()
            mark.show(i % 25 != 7)
            root.render()
            bad += mark.vis and bar.arc != [0.24983, 0.25015]
        seen[place] = (round(shown, 5), bad, any('before the client copied' in line for line in R.report))
        shutil.rmtree(d)
    check("exact angles: lost when set before the HUD is copied (and reported), kept in the outer page's OnShow",
          seen['copy'][0] == 0 and seen['copy'][1] > 400 and seen['copy'][2] and seen['frame'] == (0.00032, 0, False), str(seen))


def fly(files, flight, fps=30, cursor=None, begin=0.3675, end=0.6526, band_end=0.66):
    """Fly the speed gauge of a HUD folder on PackModel: CuiArcGuage and SwgCuiShipReticle as in the source.
    flight: [(seconds, {wings, throttle, boost, pilot, engine, accel})], cursor: place of a mouse cursor in the gauge's page.
    -> outside: drawings beyond the band; far: largest distance from the fill to the tick after 1 s at a steady speed
    without overcharge; false: drawings that show neither speed / top speed nor the client's own level; tick: updates in
    which the client found other angles than its own, so that the tick stands wrong"""
    from speedgauge import f32
    root = PackModel(UIFile.load(os.path.join(files, RETICLE)).find('ShipReticle'))
    root.force_pack()
    root.copied()
    for k in root.child('Reticles').kids:
        k.show(False)
    root.child('Reticles').kids[0].show(True)              # the crosshair's OnShow sets the exact angles
    page = root.child('Gauges').child('SpeedGauge')
    arcs = page.child('arcs')
    g, tick, over, turn = (arcs.child(n) for n in ('gauge', 'tick', 'overdrive', 'turn'))
    ship = dict(wings=False, throttle=0.0, boost=0.0, pilot=True, engine=80.0, accel=25.0)
    speed, r, own, S = 0.0, dict(outside=0, far=0.0, false=0, tick=0), list(g.arc), end - begin
    for seconds, change in flight:
        ship.update(change)
        steady = 0.0
        for _ in range(round(seconds * fps)):
            most = (ship['engine'] + ship['boost']) * (0.95 if ship['wings'] else 1.0)
            real = most * ship['throttle']
            steady = steady + 1 / fps if speed == real else 0.0
            step = ship['accel'] / fps
            speed = min(real, speed + step) if speed < real else max(real, speed - step)
            mx, wanted = ship['engine'], ship['throttle'] * ship['engine'] if ship['pilot'] else 0.0
            full = max(speed, mx)
            percent = min(speed, mx) / full + 0.005
            r['tick'] += g.arc != own
            mid = f32(g.arc[0] + f32(f32(g.arc[1] - g.arc[0]) * f32(wanted / full)))
            tick.arc = [f32(mid - f32(0.0075)), f32(mid + f32(0.0075))]
            over.show(speed > mx)
            page.child('text').text = str(int(speed * 10))
            page.render()
            if turn is not None and turn.vis:
                shown = turn.child('fill').arc[1] + turn.more['rotation']
                r['false'] += min(abs(shown - begin - S * min(1, speed / most)), abs(shown - begin - S * percent)) > 0.012
            else:
                shown = g.seen[0] + (g.seen[1] - g.seen[0]) * percent + g.more['rotation']
            r['outside'] += not begin - 1e-4 <= shown <= band_end + 6e-4
            if steady > 1 and speed <= mx and ship['pilot'] and ship['throttle'] > 0.21:
                r['far'] = round(max(r['far'], abs(shown - mid)), 4)
            if cursor:
                page.tooltip(*cursor)
    return r


def speedgauge_tests():
    import render
    import speedgauge
    from uiinc import unescape_value

    def folder(files):
        d = tempfile.mkdtemp()
        for x in os.listdir(MINI):
            shutil.copy(os.path.join(MINI, x), d)
        for key, uf in files.items():
            uf.save(os.path.join(d, key))
        return d
    at = 'ShipReticle.Gauges.SpeedGauge.arcs'
    exact = 'parent.parent.Gauges.SpeedGauge.arcs.gauge.ArcBegin=0.3675\nparent.parent.Gauges.SpeedGauge.arcs.gauge.ArcEnd=0.6526'

    def pair(tail, inside=''):
        return (f"<Page\n\tName='run'\n\tOnSizeChanged='{RUN}{tail}'\n\tPackSize='1,f'\n\tSize='3,3'\n/>",
                "<Page\n\tName='flip'\n\tSize='3,3'\n\tVisible='false'\n/>")

    def by_hand(tail, restore=None):
        """Only exact angles, or also a run/flip pair in the gauge's page and a small page, drawn last, that restores."""
        f = UIFile.load(os.path.join(MINI, RETICLE))
        f.set_attr(f.find('ShipReticle.Reticles.r0'), 'OnShow', exact)
        f.set_attr(f.find(at), 'GetsInput', 'false')
        if restore:
            f.insert_child(f.find(at), "<Page\n\tName='after'\n\tGetsInput='false'\n\tSize='8,8'\n>\n" + '\n'.join(pair(restore)) + '\n</Page>',
                           before=f.find(at).children[0])
        for p in pair(tail) if tail else ():
            f.insert_child(f.find(at), p)
        return folder({RETICLE: f})
    flight = [(6, dict(wings=True, throttle=1.0)), (3, dict(throttle=0.37)), (4, dict(wings=False, throttle=1.0)),
              (3, dict(boost=30.0)), (4, dict(boost=0.0)), (4, dict(wings=True)), (4, dict(engine=55.0)),
              (2, dict(pilot=False)), (3, dict(pilot=True, throttle=0.8))]
    files, _ = speedgauge.add(UITree.load_root(MINI))
    d = folder(files)
    script = UIFile.load(os.path.join(d, RETICLE)).find(at + '.script')
    on_script = [int(v) + 4 for v in script.get('Location').split(',')]
    good = [fly(d, flight), fly(d, flight, cursor=(110, 110)), fly(d, flight, cursor=on_script),
            fly(d, [(15, dict(throttle=1.0, engine=28.0, accel=2.0))], fps=60, cursor=(110, 110))]
    stock, longer = by_hand(None), by_hand('parent.gauge.ArcEnd=0.666', 'parent.parent.gauge.ArcEnd=0.6526')
    old = [fly(stock, flight[:4]), fly(longer, flight[:3]), fly(longer, flight[:3], cursor=(110, 110))]
    check('speed gauge: fill in the band and under the tick on every flight, also with a cursor on screen and for a slow ship',
          all(g['outside'] == g['tick'] == 0 and g['false'] < 8 and g['far'] < 0.0047 for g in good), str(good))
    check("the test finds the old faults: stock gap; a longer fill leaves the band; with a cursor the client finds the script's angles",
          old[0]['far'] > 0.0075 and old[1]['outside'] > 0 and old[1]['tick'] == 0 and old[2]['tick'] > 300, str(old))

    # fast to a low speed, then slowly up: the first change of the number comes at once and says nothing about the pace
    slow = [(0.6, dict(throttle=0.5, engine=86.8, accel=300.0)), (0.3, dict(throttle=0.2291)), (1.2, dict(throttle=0.44, accel=2.0))]
    f = UIFile.load(os.path.join(d, RETICLE))
    run = f.find(at + '.script.run')
    f.set_attr(run, 'OnSizeChanged', unescape_value(run.get('OnSizeChanged')).replace(' || parent.fr.SizeX == 1', '')
               .replace('|| parent.n.SizeX != parent.was.SizeX ? parent.gap.SizeX=30', '? parent.gap.SizeX=30'))
    hasty = folder({RETICLE: f})
    pace = fly(d, slow, fps=240)['false'], fly(hasty, slow, fps=240)['false']
    check('speed gauge: a slow ship is not taken for steady after a throttle change', pace[0] == 0 and pace[1] > 50, str(pace))

    text = subprocess.run([sys.executable, os.path.join(HERE, 'validate.py'), '--ui', MINI] +
                          [f'{key}={os.path.join(d, key)}' for key in files], capture_output=True, text=True).stdout
    warned = subprocess.run([sys.executable, os.path.join(HERE, 'validate.py'), '--ui', MINI, f'{RETICLE}={os.path.join(longer, RETICLE)}'],
                            capture_output=True, text=True).stdout
    check('validate.py: speedgauge.py clean, a repeating script that writes what the client reads gets a warning',
          '0 error(s), 0 warning(s)' in text and warned.count('the client reads') == 2, text[-60:].strip())
    out, base = {}, json.load(open(SC))
    for name, ship, history in (('open wings', dict(speed=0.95, throttle=1.0), []), ('crew', dict(speed=1.0, throttle=0.0), []),
                                ('faster', dict(speed=0.6, throttle=1.0), [dict(speed=0.95, throttle=1.0, drawings=120)])):
        R = render.Renderer(UITree.load_root(d), render.Textures([]), (1920, 1080), 1.0)
        render.Sim(R, {**base, 'ship': {**base['ship'], **ship}, 'history': history, 'drawings': 3 if history else 120}).run()
        R.render(['/HudSpace.ShipReticle'])
        g, turn, fill, tick = (R.tree.resolve('/HudSpace.' + at + '.' + n) for n in ('gauge', 'turn', 'turn.fill', 'tick'))
        out[name] = round(R.ell(fill, 'ArcEnd', 0) + float(R.r(turn, 'Rotation', 0)), 3) if R.visible(turn) else \
            f"own fill, {R.r(g, 'Rotation', 0)}, {R.visible(g)}"
        out[name + ', tick'] = round(R.ell(tick, 'ArcEnd', 0), 4)
    for x in (d, stock, longer, hasty):
        shutil.rmtree(x)
    want = 0.3675 + 0.285 * 0.6 / 0.95
    check('speedgauge.py: the preview shows it for pilot and crew, steady and accelerating',
          out['open wings'] == 0.653 and out['crew'] == 'own fill, 0.0060, True' and abs(out['faster'] - want) < 0.002 and
          out['faster, tick'] == 0.6601, str(out))


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ui', default=None)
    ap.add_argument('--tex', default=None)
    ap.add_argument('--out', default=None)
    ap.add_argument('--shot', help='a full space screenshot to test calibrate.py on')
    a = ap.parse_args()
    mini = a.ui is None
    if mini:
        a.ui, a.tex = MINI, a.tex or MINI_TEX
    a.out = a.out or tempfile.mkdtemp(prefix='swg_selftest_')
    os.makedirs(a.out, exist_ok=True)
    print(f'UI: {"built-in synthetic UI" if mini else a.ui}\noutput: {a.out}')

    def path(*p):
        return os.path.join(a.out, *p)
    tex = ['--tex', a.tex] if a.tex else []

    def scenario(name, **kw):
        sc = json.load(open(SC))
        sc.update(kw)
        json.dump(sc, open(path(name), 'w'))
        return path(name)

    # ---- files
    files = sorted(glob.glob(os.path.join(a.ui, '*.inc')) + glob.glob(os.path.join(a.ui, '*.ui')))
    bad = []
    for f in files:
        try:
            u = UIFile.load(f)
            u._queue(0, 0, '')
            u.commit()
            if u.text != open(f, 'rb').read().decode('latin-1'):
                bad.append(f)
        except Exception as ex:  # noqa: BLE001
            bad.append(f'{f}: {ex}')
    check('files parse and round-trip', bool(files) and not bad, f'{len(files) - len(bad)}/{len(files)}', '\n'.join(bad))
    ret, radar = os.path.join(a.ui, RETICLE), os.path.join(a.ui, RADAR)
    if os.path.exists(ret):
        cp = path('ret_edit.inc')
        shutil.copy(ret, cp)
        open(path('snip.inc'), 'w').write("<Page\n\tName='selftestPage'\n\tSize='10,10'\n>\n\t<Image\n\t\tName='img'\n\t/>\n</Page>\n")
        steps = [['insert', cp, 'ShipReticle', path('snip.inc'), '--first'],
                 ['clone', cp, 'ShipReticle.selftestPage', 'selftestClone', '--set', 'Opacity=0.5'],
                 ['move', cp, 'ShipReticle.selftestClone', 'ShipReticle.Gauges'],
                 ['delete', cp, 'ShipReticle.Gauges.selftestClone'],
                 ['delete', cp, 'ShipReticle.selftestPage']]
        okk = all(tool('uiinc.py', *st)[0] == 0 for st in steps)
        check('insert/clone/move/delete, then undone, is byte-identical', okk and open(cp, 'rb').read() == open(ret, 'rb').read())
    f = UIFile.load(os.path.join(MINI, RETICLE))
    f.insert_child(f.find('ShipReticle'), "\t<Image\n\t\tName='selftestScript'\n\t\tOnShow='a=1\nb=2\n  c=3'\n\t\tTooltip='x\n\ty'\n\t/>")
    f.commit()
    n = f.find('ShipReticle.selftestScript')
    check('insert keeps multi-line values as written', n.get('OnShow') == 'a=1\nb=2\n  c=3' and n.get('Tooltip') == 'x\n\ty',
          repr(n.get('OnShow')))
    sd = path('string', 'en')
    os.makedirs(sd, exist_ok=True)
    stfp = os.path.join(sd, 'ui_spacehud.stf')
    rc1, _ = tool('stf.py', 'new', stfp, 'incoming_missile=SELFTEST MISSILE', 'x=y')
    rc2, out = tool('stf.py', 'get', stfp, 'incoming_missile')
    check('string table write/read', rc1 == 0 and rc2 == 0 and out.strip() == 'SELFTEST MISSILE', out=out)

    edit_tests()

    # ---- validator
    for name in ('ui_hud_space.inc', RADAR, RETICLE):
        src = os.path.join(a.ui, name)
        if not os.path.exists(src):
            continue
        shutil.copy(src, path(name))
        rc, out = tool('validate.py', '--ui', a.ui, f'{name}={path(name)}')
        check(f'validate untouched {name}', rc == 0 and '\n0 error' in out, out=out)
    shield = UIFile.load(radar).find(SQ + 'shields.LTshield') if os.path.exists(radar) else None
    if shield is not None:
        f = UIFile.load(radar)
        f.rename(f.find(SQ + 'shields.LTshield'), 'renamedForSelftest')
        f.save(path('broken_radar.inc'))
        rc, out = tool('validate.py', '--ui', a.ui, f'{RADAR}={path("broken_radar.inc")}')
        check('planted CodeData break is an error', rc == 1 and 'shieldsFrontLeft' in out, out=out)
        rc, out = tool('uiinc.py', 'diff', radar, path('broken_radar.inc'))
        check('diff reports the rename', 'renamedForSelftest' in out, out=out)
        f = UIFile.load(radar)
        f.set_attr(f.find(SQ + 'shields.LTshield'), 'Thickness', '99.123')
        f.insert_child(f.find(SQ + 'shields'), "<Ellipse\n\tName='selftestArc'\n\tArcBegin='0.301'\n\tArcEnd='0.303'\n"
                                               "\tColor='#FF0000'\n\tSize='20,20'\n\tThickness='2.00'\n\tVisible='1'\n"
                                               "\tOnShow='../LTshield.visible=true\nSizeY=20000\nPercent=0.5\nColor=#FF0000'\n"
                                               "\tOpacity='0.50'\n\tOpacityRelativeMin='0.20'\n/>")
        f.insert_child(f.find(SQ + 'shields'), ellipse('selftestOff', -30, 20, 21, 20, 0, 1, 2))
        f.save(path('bad_ellipse.inc'))
        rc, out = tool('validate.py', '--ui', a.ui, f'{RADAR}={path("bad_ellipse.inc")}')
        want = ('more than half the smaller Size', 'more than 2 decimals', 'is empty', 'no InnerRadiusColor',
                'not a valid bool', 'unquoted path', 'above its MaximumSize', "inner edge's opacity above 1",
                'visible in the file', 'no common area with its parent', 'is not round', 'has no Percent property',
                'no colour is assigned')
        miss = [w for w in want if w not in out]
        check('planted ellipse, boolean and script defects are reported', rc == 1 and not miss, f'missing {miss}' if miss else '', out)
    if mini:
        f = UIFile.load(os.path.join(MINI, RETICLE))
        r = f.find('ShipReticle.Reticles')
        f.insert_child(r, ellipse('dot', 16, 16, 8, 8, 0, 1, 4), before=r.children[1])
        f.save(path('reordered.inc'))
        rc, out = tool('validate.py', '--ui', a.ui, f'{RETICLE}={path("reordered.inc")}')
        check('an Ellipse among the reticles is reported as a new preset', "'dot'" in out and 'new number' in out, out=out)
    rc, out = tool('artgen.py', '--demo', '-o', path('art'))
    dds = path('art', 'ui_custom_hud.dds')
    ok = rc == 0 and os.path.exists(dds)
    if ok:
        from PIL import Image
        ok = Image.open(dds).size[0] >= 16
    check('artgen demo atlas', ok, out=out)
    if ok and os.path.exists(ret):
        f = UIFile.load(ret)
        f.insert_child(f.find('ShipReticle'), "<Image\n\tName='selftestArt'\n\tSize='16,16'\n\tSourceResource="
                                              "'ui_shader_add:ui_custom_hud'\n\tSourceRect='0,0,999,16'\n/>")
        f.save(path(RETICLE))
        rc, out = tool('validate.py', '--ui', a.ui, '--tex', path('art'), f'{RETICLE}={path(RETICLE)}')
        check('validate --tex flags an out-of-bounds SourceRect', 'goes outside ui_custom_hud' in out, out=out)

    # ---- scripts and shapes (always on the synthetic UI)
    script_tests()
    shape_tests()
    straight_bar_tests()
    strip_tests()
    follow_tests()
    life_tests()
    speedgauge_tests()

    # ---- renderer
    base = ['--ui', a.ui, *tex]
    rc, out = tool('render.py', *base, '--scenario', SC, '--target', '/HudSpace.ShipReticle', '--target', '/HudSpace.radar',
                   '--target', '/HudSpace.AllTargets', '--crop', 'auto', '-o', path('render.png'))
    check('render reticle, radar and arrows', rc == 0, out=out)
    sc = scenario('planar.json', radar='radarPlanar', contacts=[{'pos': [2000, 1200, 1500]}, {'pos': [-1500, -900, 800]}])
    rc, out = tool('render.py', *base, '--scenario', sc, '--target', '/HudSpace.radar', '--crop', 'auto', '-o', path('planar.png'))
    check('render the planar radar', rc == 0, out=out)
    sc = scenario('missile.json', missile_lock={'start': 0.0})
    rc, out = tool('render.py', *base, '--scenario', sc, '--strings', sd, '--target', '/HudSpace.missileLockOnYou',
                   '--animate', '0.3', '--fps', '10', '-o', path('missile.gif'))
    nfr = 0
    if rc == 0:
        from PIL import Image, ImageSequence
        nfr = sum(1 for _ in ImageSequence.Iterator(Image.open(path('missile.gif'))))
    check('missile-lock shake animation', nfr >= 2, f'{nfr} distinct frames', out)
    import cairocffi
    import render as _r
    ctx = cairocffi.Context(cairocffi.ImageSurface(cairocffi.FORMAT_ARGB32, 10, 10))
    ctx.select_font_face('DejaVu Sans')
    ctx.set_font_size(12)
    R0 = _r.Renderer.__new__(_r.Renderer)
    lines = _r.Renderer.wrap_lines(R0, ctx, None, [[('one two three four five six seven', (1, 1, 1))]], 60, 2, True)
    txt = [''.join(t for t, _ in ln) for ln in lines]
    check('wrap: MaxLines + ellipsis, no trailing space', len(txt) == 2 and txt[1].endswith('...') and not txt[0].endswith(' '), str(txt))
    if mini:
        R = _r.Renderer(UITree.load_root(a.ui), _r.Textures([a.tex]), (1920, 1080), 1.0)
        base_sc = json.load(open(SC))
        base_sc['ship']['shield_back'] = 0.0
        _r.Sim(R, base_sc).run()
        R.render(['/HudSpace.radar'])
        relay, blip = R.tree.resolve('/HudSpace.radar.relay'), R.tree.resolve('/HudSpace.' + SQ + 'blips.blip_default')
        check('render runs OnShow (text relay)', R.visible(relay) and R.text_of(relay) == '4096', R.text_of(relay))
        w, h = R.r(blip, 'size', (0, 0))
        check('render runs OnSizeChanged (blip scaled by 3)', w >= 9 and w % 3 == 0 and h == w - 1, f'{w}x{h}')
        shown = []
        for k in (0, 2):
            R2 = _r.Renderer(UITree.load_root(a.ui), _r.Textures([a.tex]), (1920, 1080), 1.0)
            _r.Sim(R2, {**base_sc, 'reticle': k}).run()
            shown.append(R2.visible(R2.tree.resolve('/HudSpace.ShipReticle.Reticles.cross')))
        check('a companion page follows its reticle', shown == [False, True], str(shown))
        # band 0.14 -> -0.16: the tick's OnShow shortens the gauge by half a tick (0.0075) at both ends
        ends = []
        for energy in (0.0, 1.0, 1.25):
            R2 = _r.Renderer(UITree.load_root(a.ui), _r.Textures([a.tex]), (1920, 1080), 1.0)
            _r.Sim(R2, {**base_sc, 'ship': {**base_sc['ship'], 'capacitor': energy}}).run()
            arcs = {k: R2.tree.resolve(f'/HudSpace.ShipReticle.Gauges.WeaponGauge.arcs.{k}') for k in ('gauge', 'tick', 'overdrive')}
            ends.append({k: (round(R2.ell(n, 'ArcBegin', 0), 4), round(R2.ell(n, 'ArcEnd', 1), 4)) for k, n in arcs.items()})
        check('tick inside the band: exactly at both ends, overdrive uses the finer angles',
              ends[0]['tick'] == (0.125, 0.14) and ends[1]['tick'] == (-0.16, -0.145) and
              ends[2]['overdrive'] == (-0.1525, 0.1325), str([e['tick'] for e in ends]))
        # the same by the OnShow of the crosshair: here the speed gauge, band 0.36 -> 0.66
        ed = path('ui_cross')
        shutil.copytree(a.ui, ed, dirs_exist_ok=True)
        f = UIFile.load(os.path.join(ed, RETICLE))
        arc = 'parent.parent.Gauges.SpeedGauge.arcs.gauge.'
        f.set_attr(f.find('ShipReticle.Reticles.r1'), 'OnShow', f'{arc}ArcBegin=0.3675\n{arc}ArcEnd=0.6525')
        f.save(f.path)
        ends = []
        for speed in (0.0, 1.0, 1.25):
            R2 = _r.Renderer(UITree.load_root(ed), _r.Textures([a.tex]), (1920, 1080), 1.0)
            _r.Sim(R2, {**base_sc, 'reticle': 1, 'ship': {**base_sc['ship'], 'speed': speed, 'throttle': speed}}).run()
            R2.render(['/HudSpace.ShipReticle'])
            for k in ('tick', 'overdrive'):
                n = R2.tree.resolve('/HudSpace.ShipReticle.Gauges.SpeedGauge.arcs.' + k)
                ends.append((round(R2.ell(n, 'ArcBegin', 0), 4), round(R2.ell(n, 'ArcEnd', 1), 4)))
        check("gauge angles set by the crosshair's OnShow: tick and overdrive follow",
              ends[0] == (0.36, 0.375) and ends[2] == (0.645, 0.66) and ends[5] == (0.6525, 0.3675), str(ends))
        places = []
        for x, y, scale, out in ((700, 300, 1.0, True), (1501, 777, 1.4, True), (700, 300, 1.0, False)):
            R2 = _r.Renderer(UITree.load_root(a.ui), _r.Textures([a.tex]), (1920, 1080), scale)
            _r.Sim(R2, {**base_sc, 'lead_indicator': [x, y], 'lead_out_of_range': out}).run()
            mark, follow, copy = (R2.tree.resolve('/HudSpace.AllTargets.' + k) for k in
                                  ('targetLeadIndicatorOutOfRange', 'follow', 'follow.copy'))
            g, c = R2.layout(mark), R2.layout(copy)
            places.append(R2.visible(follow) == out and R2.visible(mark) == out and (not out or (g['ax'], g['ay']) == (c['ax'], c['ay'])))
        check('render runs the follow script and shows either lead marker', all(places), str(places))
        R2 = _r.Renderer(UITree.load_root(a.ui), _r.Textures([a.tex]), (1920, 1080), 1.0)
        _r.Sim(R2, {**base_sc, 'selection_boxes': [{'screen': [1300, 200, 80, 60], 'kind': 'group'},
                                                   {'screen': [1500, 200, 80, 60], 'kind': 'hover'}]}).run()
        import numpy as np
        surf = R2.render(['/HudSpace'], bg='#000000')
        im = np.frombuffer(surf.get_data(), np.uint8).reshape(1080, 1920, 4)[..., [2, 1, 0]]
        got = [tuple(int(v) for v in im[y, x]) for x, y in ((1302, 258), (1325, 210), (1502, 258), (1525, 210), (502, 380))]
        near = [all(abs(g - w) < 40 for g, w in zip(p, q)) for p, q in
                zip(got, ((0, 255, 0), (32, 48, 64), (0, 255, 68), (32, 48, 64), (0, 0, 0)))]
        check('selection boxes: ship boxes in the group colour, inner colours kept, template hidden', all(near), str(got))
        stale = path('stale.png')
        shutil.copy(os.path.join(MINI_TEX, 'mini_shapes.png'), stale)
        rc, out = tool('render.py', *tex, '--ui', a.ui, '--scenario', path('no_such.json'), '-o', stale)
        check('a failed render leaves no old picture behind', rc != 0 and not os.path.exists(stale))
        check('a shield at 0 is hidden', not R.visible(R.tree.resolve('/HudSpace.' + SQ + 'shields.LBshield')))
    sw, sh = json.load(open(SC)).get('screen', [1920, 1080])
    lx, ly = int(sw * 0.58), int(sh * 0.42)
    sc = scenario('overlay.json', lead_indicator=[lx, ly], lead_color='#E85252',
                  waypoints=[{'screen': [int(sw * 0.45), int(sh * 0.27)], 'distance': 1200}],
                  brackets=[{'screen': [int(sw * 0.45), int(sh * 0.29)], 'radius': 95, 'kind': 'other'},
                            {'screen': [int(sw * 0.61), int(sh * 0.42)], 'radius': 12, 'kind': 'enemy', 'selected': True}])
    rc, out = tool('render.py', *base, '--scenario', sc, '--target', '/HudSpace', '--at', f'{lx},{ly}', '-o', path('overlay.png'))
    sec = out.split('drawn here', 1)[1] if 'drawn here' in out else ''
    first = next((x for x in sec.splitlines()[1:] if x.strip()), '')
    check('overlays render, --at finds the lead indicator', rc == 0 and 'targetLeadIndicator' in first, out=out)

    # ---- other tools
    if os.path.exists(radar):
        rc, out = tool('index.py', '--ui', a.ui, RADAR, '--scenario', SC, '-o', path('index.md'))
        check('index', rc == 0, out=out)
    if shield is not None:
        for name, attr, val in (('hl_a.inc', 'Thickness', '16.00'), ('hl_b.inc', 'Percent', '0.30')):
            f = UIFile.load(radar)
            f.set_attr(f.find(SQ + 'shields.LTshield'), attr, val)
            f.save(path(name))
        rc, out = tool('preview_sheet.py', *base, '--scenario', SC, '--variant', 'Original=',
                       '--variant', f'A={RADAR}={path("hl_a.inc")}', '--variant', f'B={RADAR}={path("hl_b.inc")}',
                       '--target', '/HudSpace.radar', '--highlight', '-o', path('highlight.png'))
        check('--highlight boxes a visible edit and reports a runtime-overwritten one',
              rc == 0 and 'A / Default: 1 changed area' in out and 'B / Default: NO visible change' in out, out=out)
    from palette import palettes, resolve
    pals = [(n, r) for n, r in palettes(UITree.load_root(a.ui, 'ui_root.ui'), False) if resolve(r, 'text1') and resolve(r, 'contrast1')]
    if pals:
        want = pals[len(pals) // 2]
        rc, out = tool('palette.py', '--ui', a.ui, 'match', '--color', f"{resolve(want[1], 'text1')}=text1",
                       '--color', f"{resolve(want[1], 'contrast1')}=contrast1")
        best = next((x.split(':', 1)[1].split('(')[0].strip() for x in out.splitlines() if x.startswith('best match')), '')
        # palettes can share colours: any palette with identical entries is a correct answer
        same = {n for n, r in pals if resolve(r, 'text1') == resolve(want[1], 'text1') and
                resolve(r, 'contrast1') == resolve(want[1], 'contrast1')}
        check('palette match', rc == 0 and best in same, best, out)
    if a.shot or mini:
        shot, truth = a.shot, None
        if not shot:                                # a rendered picture stands in for the screenshot
            truth = (1.4, 980, 500)
            sc = scenario('fake_shot.json', scale=truth[0], screen_center=list(truth[1:]))
            shot = path('fake_shot.png')
            tool('render.py', *base, '--scenario', sc, '--target', '/HudSpace.ShipReticle', '-o', shot)
        rc, out = tool('calibrate.py', '--ui', a.ui, *(tex or ['--tex', a.out]), shot, '-o', path('calib.json'),
                       '--overlay', path('calib.png'))
        line = next((x for x in out.splitlines() if x.startswith('UI scale')), out[-300:])
        if truth:                                   # here the right answer is known, so check the numbers
            ok = rc == 0
            if ok:
                c = json.load(open(path('calib.json')))
                ok = abs(c['scale'] - truth[0]) < 0.03 and math.dist(c['screen_center'], truth[1:]) < 5
        else:
            ok = rc == 0 and '(good)' in line
        check('calibrate', ok, line, out)

    print('\nALL OK' if not fails else '\nFAILED: ' + ', '.join(fails))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
