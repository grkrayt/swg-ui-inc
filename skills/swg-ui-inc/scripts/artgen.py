#!/usr/bin/env python3
"""
artgen.py - draw NEW UI art (blips, arcs, arrows, brackets, glows ...) into a texture the client can load,
and emit the .inc snippets that use it.

    artgen.py SPEC.json --name ui_custom_hud -o OUT_DIR                 new power-of-two atlas
    artgen.py SPEC.json --name ui_space_hud_mod -o OUT_DIR \\
              --into TEX_DIR/ui_space_hud.dds --ui UI_DIR                add to FREE space of an existing atlas
    artgen.py --demo -o OUT_DIR                                          sample spec + sheet

Outputs in OUT_DIR:
    <name>.dds          uncompressed A8R8G8B8, 1 mip - the same format as the stock ui_space_hud.dds
                        (--dxt5 for compressed; DXT needs width/height multiples of 4)
    <name>.png          the same pixels, for review
    <name>_sheet.png    every shape on a dark background, tinted with its preview colour, outlined + labelled
    <name>_styles.inc   one <ImageStyle> per shape + an example <Image> per shape (paste where needed)
    <name>.json         name -> SourceRect map
    <name>_<shape>.dds  one file per 'ellipse_profile' shape (Ellipses stretch the WHOLE texture over each
                        segment, so their art cannot share an atlas)

How the client finds it: SourceResource/Source 'shader:texture' -> shader/<shader>.sht with
texture/<texture>.dds bound to its MAIN slot (CuiLayer::TextureCanvas). Any UI shader works with any texture;
no shader part = shader/uicanvas_filtered.sht. So a new texture only needs texture/<name>.dds in the
client's override folder or a TRE. Art is drawn WHITE by default so the element's Color / palette entry
(PalColor) tints it, exactly like the stock blips and arcs.

SPEC.json: {"shapes": [ {"name": "blipDiamond", "kind": "diamond", "size": [16,16], ...}, ... ]}
Common keys: name, kind, size [w,h] (texture pixels), color ('#FFFFFF'), opacity (1), stroke (0 = filled,
else outline width), margin (px kept clear inside the box; default = glow*2 + 1), rotate (degrees),
glow (blur radius px, 0 = none), glow_strength (1), glow_color, preview_color (sheet tint only).
Kinds and their extra keys:
    disc                      filled circle
    ring        thickness     circle outline band
    arc         thickness, begin, end   ring segment; begin/end in TURNS from 3 o'clock clockwise (UIEllipse)
    square / rect             (rect: radius = corner radius)
    diamond, hexagon, star (points=5, inner=0.45)
    triangle    dir           up/down/left/right
    chevron     dir, thickness
    arrow       dir, head (0..1 of length), shaft (0..1 of width)
    plus / x    thickness
    bracket     corner (tl/tr/bl/br), thickness, arm (0..1)    reticle corner
    line        thickness, angle (deg)
    glow        falloff (exponent, 2)                           soft radial dot (use with ui_shader_add)
    polygon     points [[x,y],...] in 0..1 box units
    ellipse_profile  stops [[u, alpha], ...]   u = 0 inner edge .. 1 outer edge of an Ellipse band
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    import cairocffi as cairo
except ImportError:          # pragma: no cover
    import cairo  # type: ignore

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PAD = 2          # clear pixels around every packed shape (bilinear filtering bleeds into neighbours)


# ----------------------------------------------------------------- colours / dds
def hexrgb(s, default=(1.0, 1.0, 1.0)):
    if not s:
        return default
    s = str(s).lstrip('#')
    if len(s) != 6:
        return default
    return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def write_dds(img: Image.Image, path: str, dxt5: bool = False):
    """A8R8G8B8 (or DXT5) DDS with a header like the stock UI textures (flags 0x100F, 1 mip, caps TEXTURE)."""
    img = img.convert('RGBA')
    if dxt5:
        if img.width % 4 or img.height % 4:
            raise ValueError('DXT5 needs width and height that are multiples of 4')
        img.save(path, pixel_format='DXT5')
        b = bytearray(open(path, 'rb').read())
        linear = max(1, (img.width + 3) // 4) * max(1, (img.height + 3) // 4) * 16
        struct.pack_into('<I', b, 20, linear)      # pitchOrLinearSize
        struct.pack_into('<I', b, 28, 1)           # mipMapCount
        open(path, 'wb').write(bytes(b))
    else:
        img.save(path)
        b = bytearray(open(path, 'rb').read())
        struct.pack_into('<I', b, 28, 1)
        open(path, 'wb').write(bytes(b))
    chk = Image.open(path)
    chk.load()
    if chk.size != img.size:
        raise RuntimeError(f'{path}: DDS round-trip failed')


# ----------------------------------------------------------------- drawing
def _poly(ctx, pts):
    ctx.move_to(*pts[0])
    for p in pts[1:]:
        ctx.line_to(*p)
    ctx.close_path()


def _dir_rot(d):
    return {'up': 0, 'right': 90, 'down': 180, 'left': 270}.get(str(d or 'up').lower(), 0)


def draw_shape(sp: dict) -> Image.Image:
    kind = sp['kind'].lower()
    w, h = [int(v) for v in sp.get('size', [16, 16])]
    glow = float(sp.get('glow', 0))
    stroke = float(sp.get('stroke', 0))
    margin = float(sp.get('margin', glow * 2 + 1 if glow else 1)) + stroke / 2.0
    rgb = hexrgb(sp.get('color'))
    alpha = float(sp.get('opacity', 1.0))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(surf)
    ctx.set_antialias(cairo.ANTIALIAS_BEST)
    cx, cy = w / 2.0, h / 2.0
    bw, bh = w - 2 * margin, h - 2 * margin       # drawable box
    rot = float(sp.get('rotate', 0))
    if kind in ('triangle', 'chevron', 'arrow'):
        rot += _dir_rot(sp.get('dir'))
    if rot:
        ctx.translate(cx, cy)
        ctx.rotate(math.radians(rot))
        ctx.translate(-cx, -cy)
        if int(round(rot)) % 180 == 90:
            bw, bh = bh, bw
    x0, y0 = cx - bw / 2, cy - bh / 2
    R = min(bw, bh) / 2
    th = float(sp.get('thickness', max(1.0, R * 0.25)))
    filled = True

    if kind == 'disc':
        ctx.arc(cx, cy, R, 0, 2 * math.pi)
    elif kind == 'ring':
        ctx.arc(cx, cy, R, 0, 2 * math.pi)
        ctx.new_sub_path()
        ctx.arc_negative(cx, cy, max(0.0, R - th), 2 * math.pi, 0)
        ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    elif kind == 'arc':
        a0 = float(sp.get('begin', 0.0)) * 2 * math.pi
        a1 = float(sp.get('end', 0.25)) * 2 * math.pi
        ctx.arc(cx, cy, R, a0, a1)
        ctx.arc_negative(cx, cy, max(0.0, R - th), a1, a0)
        ctx.close_path()
    elif kind in ('square',):
        s = min(bw, bh)
        ctx.rectangle(cx - s / 2, cy - s / 2, s, s)
    elif kind == 'rect':
        r = float(sp.get('radius', 0))
        if r > 0:
            r = min(r, bw / 2, bh / 2)
            ctx.new_sub_path()
            ctx.arc(x0 + bw - r, y0 + r, r, -math.pi / 2, 0)
            ctx.arc(x0 + bw - r, y0 + bh - r, r, 0, math.pi / 2)
            ctx.arc(x0 + r, y0 + bh - r, r, math.pi / 2, math.pi)
            ctx.arc(x0 + r, y0 + r, r, math.pi, 1.5 * math.pi)
            ctx.close_path()
        else:
            ctx.rectangle(x0, y0, bw, bh)
    elif kind == 'diamond':
        _poly(ctx, [(cx, y0), (x0 + bw, cy), (cx, y0 + bh), (x0, cy)])
    elif kind == 'hexagon':
        _poly(ctx, [(cx + R * math.cos(math.pi / 3 * i + math.pi / 6), cy + R * math.sin(math.pi / 3 * i + math.pi / 6))
                    for i in range(6)])
    elif kind == 'star':
        n = int(sp.get('points', 5))
        ri = R * float(sp.get('inner', 0.45))
        pts = []
        for i in range(2 * n):
            rr = R if i % 2 == 0 else ri
            a = -math.pi / 2 + i * math.pi / n
            pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        _poly(ctx, pts)
    elif kind == 'triangle':
        _poly(ctx, [(cx, y0), (x0 + bw, y0 + bh), (x0, y0 + bh)])
    elif kind == 'chevron':
        t = th
        _poly(ctx, [(x0, y0 + bh), (cx, y0), (x0 + bw, y0 + bh), (x0 + bw - t * 1.2, y0 + bh),
                    (cx, y0 + t * 1.9), (x0 + t * 1.2, y0 + bh)])
    elif kind == 'arrow':
        head = float(sp.get('head', 0.5)) * bh
        shaft = float(sp.get('shaft', 0.35)) * bw
        _poly(ctx, [(cx, y0), (x0 + bw, y0 + head), (cx + shaft / 2, y0 + head), (cx + shaft / 2, y0 + bh),
                    (cx - shaft / 2, y0 + bh), (cx - shaft / 2, y0 + head), (x0, y0 + head)])
    elif kind in ('plus', 'x'):
        if kind == 'x':
            ctx.translate(cx, cy); ctx.rotate(math.pi / 4); ctx.translate(-cx, -cy)
            L = min(bw, bh) * 0.7071 * 1.4
        else:
            L = float(round(min(bw, bh)))
        ctx.rectangle(cx - th / 2, cy - L / 2, th, L)
        ctx.rectangle(cx - L / 2, cy - th / 2, L, th)
        ctx.set_fill_rule(cairo.FILL_RULE_WINDING)
    elif kind == 'bracket':
        arm = float(sp.get('arm', 0.6))
        c = str(sp.get('corner', 'tl')).lower()
        L, t = float(round(min(bw, bh) * arm)), float(round(th))
        pts = [(x0, y0), (x0 + L, y0), (x0 + L, y0 + t), (x0 + t, y0 + t), (x0 + t, y0 + L), (x0, y0 + L)]
        fx, fy = ('r' in c), ('b' in c)
        pts = [((2 * cx - px) if fx else px, (2 * cy - py) if fy else py) for px, py in pts]
        _poly(ctx, pts)
    elif kind == 'line':
        a = math.radians(float(sp.get('angle', 0)))
        L = math.hypot(bw, bh) if a % (math.pi / 2) else (bw if abs(math.cos(a)) > 0.5 else bh)
        ctx.translate(cx, cy); ctx.rotate(a)
        ctx.rectangle(-L / 2, -th / 2, L, th)
    elif kind == 'glow':
        fall = float(sp.get('falloff', 2.0))
        g = cairo.RadialGradient(cx, cy, 0, cx, cy, R)
        for i in range(9):
            u = i / 8
            g.add_color_stop_rgba(u, *rgb, alpha * (1 - u) ** fall)
        ctx.set_source(g)
        ctx.paint()
        filled = None
    elif kind == 'polygon':
        pts = [(x0 + px * bw, y0 + py * bh) for px, py in sp['points']]
        _poly(ctx, pts)
    elif kind == 'ellipse_profile':
        stops = sp.get('stops') or [[0, 0], [0.5, 1], [1, 0]]
        g = cairo.LinearGradient(0, 0, w, 0)
        for u, a in stops:
            g.add_color_stop_rgba(float(u), *rgb, alpha * float(a))
        ctx.set_source(g)
        ctx.paint()
        filled = None
    else:
        raise ValueError(f"unknown kind '{kind}'")

    if filled is not None:
        ctx.set_source_rgba(*rgb, alpha)
        if stroke > 0:
            ctx.set_line_width(stroke)
            ctx.set_line_join(cairo.LINE_JOIN_MITER)
            ctx.stroke()
        else:
            ctx.fill()
    surf.flush()
    img = _surface_to_pil(surf)
    if glow > 0:
        a = img.getchannel('A').filter(ImageFilter.GaussianBlur(glow))
        a = a.point(lambda v: min(255, int(v * float(sp.get('glow_strength', 1.0)))))
        gc = tuple(int(c * 255) for c in hexrgb(sp.get('glow_color'), rgb))
        glow_img = Image.new('RGBA', img.size, gc + (0,))
        glow_img.putalpha(a)
        img = Image.alpha_composite(glow_img, img)
    return img


def _surface_to_pil(surf) -> Image.Image:
    w, h = surf.get_width(), surf.get_height()
    buf = np.frombuffer(surf.get_data(), np.uint8).reshape(h, surf.get_stride() // 4, 4)[:, :w]
    b, g, r, a = [buf[..., i].astype(np.float32) for i in range(4)]
    nz = a > 0
    out = np.zeros((h, w, 4), np.uint8)
    for i, ch in enumerate((r, g, b)):              # un-premultiply
        v = np.zeros_like(ch)
        v[nz] = ch[nz] * 255.0 / a[nz]
        out[..., i] = np.clip(v + 0.5, 0, 255).astype(np.uint8)
    out[..., 3] = a.astype(np.uint8)
    return Image.fromarray(out, 'RGBA')


# ----------------------------------------------------------------- packing
def pack_new(imgs, max_side=2048):
    """Shelf-pack into the smallest power-of-two square-ish texture. -> (W, H, {name: (x, y)})"""
    items = sorted(imgs.items(), key=lambda kv: (-kv[1].height, -kv[1].width))
    side = 16
    while side <= max_side:
        for W, H in ((side, side // 2), (side, side)):
            if H < 1:
                continue
            pos, x, y, shelf = {}, PAD, PAD, 0
            ok = True
            for name, im in items:
                if x + im.width + PAD > W:
                    x, y = PAD, y + shelf + PAD
                    shelf = 0
                if x + im.width + PAD > W or y + im.height + PAD > H:
                    ok = False
                    break
                pos[name] = (x, y)
                x += im.width + PAD
                shelf = max(shelf, im.height)
            if ok:
                return W, H, pos
        side *= 2
    raise ValueError('shapes do not fit in a 2048 texture')


def pack_into(base: Image.Image, imgs, used_rects):
    """Place shapes in pixels that are transparent AND not inside any referenced SourceRect."""
    W, H = base.size
    occ = np.asarray(base.getchannel('A')) > 0
    for r in used_rects:
        x0, y0, x1, y1 = r
        xa, xb = sorted((x0, x1))
        ya, yb = sorted((y0, y1))
        occ[max(0, ya):min(H, yb), max(0, xa):min(W, xb)] = True
    # dilate by PAD
    from PIL import ImageFilter as _F
    occ_img = Image.fromarray((occ * 255).astype(np.uint8)).filter(_F.MaxFilter(2 * PAD + 1))
    occ = np.asarray(occ_img) > 0
    pos = {}
    for name, im in sorted(imgs.items(), key=lambda kv: -(kv[1].width * kv[1].height)):
        w, h = im.width, im.height
        ii = np.pad(occ.astype(np.int32), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        sums = ii[h:, w:] - ii[:-h, w:] - ii[h:, :-w] + ii[:-h, :-w]
        free = np.argwhere(sums == 0)
        if not len(free):
            raise ValueError(f"no free {w}x{h} area left for '{name}' (largest free square now: "
                             f"{largest_free_square(occ)} px). Use a new texture (drop --into) or smaller shapes.")
        y, x = free[0]
        pos[name] = (int(x), int(y))
        y0, y1, x0, x1 = max(0, y - PAD), min(H, y + h + PAD), max(0, x - PAD), min(W, x + w + PAD)
        occ = occ.copy()
        occ[y0:y1, x0:x1] = True
    return pos


def largest_free_square(occ):
    """Side of the biggest all-free square (dynamic programming on the occupancy mask)."""
    free = ~occ
    H, W = free.shape
    best, prev = 0, np.zeros(W + 1, np.int32)
    for y in range(H):
        cur = np.zeros(W + 1, np.int32)
        row = free[y]
        for x in range(W):
            if row[x]:
                cur[x + 1] = 1 + min(prev[x], prev[x + 1], cur[x])
        best = max(best, int(cur.max()))
        prev = cur
    return max(0, best - 2 * PAD)


# ----------------------------------------------------------------- outputs
def snippets(tex, shader, rects, shapes):
    src = f'{shader}:{tex}' if shader else tex
    out = [f'<!-- artgen: texture/{tex}.dds  ({len(rects)} shapes). Put the ImageStyles in a styles Namespace',
           '     (e.g. ui_styles.inc) and refer to them with Style=\'/Styles....name\', or use the Image form. -->']
    for sp in shapes:
        n = sp['name']
        if n not in rects:
            continue
        x0, y0, x1, y1 = rects[n]
        out.append(f"<ImageStyle\n\tName='{n}'\n\tSource='{src}'\n\tSourceRect='{x0},{y0},{x1},{y1}'\n/>")
    out.append('<!-- example Images -->')
    for sp in shapes:
        n = sp['name']
        if n not in rects:
            continue
        x0, y0, x1, y1 = rects[n]
        out.append(f"<Image\n\tName='{n}'\n\tSize='{x1 - x0},{y1 - y0}'\n\tSourceResource='{src}'\n"
                   f"\tSourceRect='{x0},{y0},{x1},{y1}'\n/>")
    return '\n'.join(out) + '\n'


def sheet(imgs, shapes, path):
    cell = max(max(im.width, im.height) for im in imgs.values()) * 3 + 20
    cols = min(6, len(imgs))
    rows = (len(imgs) + cols - 1) // cols
    W, H = cols * cell, rows * (cell + 18)
    out = Image.new('RGBA', (W, H), (12, 15, 20, 255))
    d = ImageDraw.Draw(out)
    try:
        font = ImageFont.truetype('DejaVuSans.ttf', 12)
    except OSError:
        font = ImageFont.load_default()
    for i, sp in enumerate(s for s in shapes if s['name'] in imgs):
        im = imgs[sp['name']]
        k = max(1, int((cell - 20) / max(im.width, im.height)))
        big = im.resize((im.width * k, im.height * k), Image.NEAREST)
        tint = hexrgb(sp.get('preview_color'), None)
        if tint:
            arr = np.asarray(big).astype(np.float32)
            arr[..., :3] *= np.array(tint, np.float32)
            big = Image.fromarray(arr.astype(np.uint8), 'RGBA')
        cx, cy = (i % cols) * cell, (i // cols) * (cell + 18)
        ox, oy = cx + (cell - big.width) // 2, cy + 4 + (cell - 20 - big.height) // 2
        out.alpha_composite(big, (ox, oy))
        d.rectangle([ox - 1, oy - 1, ox + big.width, oy + big.height], outline=(70, 80, 95))
        d.text((cx + 6, cy + cell - 10), f"{sp['name']} {im.width}x{im.height}", fill=(200, 210, 220), font=font)
    out.save(path)


DEMO = {"shapes": [
    {"name": "blipCircle", "kind": "disc", "size": [16, 16], "preview_color": "#FF3030"},
    {"name": "blipDiamond", "kind": "diamond", "size": [16, 16], "preview_color": "#FFDD00"},
    {"name": "blipTriangle", "kind": "triangle", "size": [16, 16], "preview_color": "#30FF60"},
    {"name": "blipSquareCapital", "kind": "square", "size": [16, 16], "stroke": 2, "preview_color": "#FF3030"},
    {"name": "blipRing", "kind": "ring", "size": [16, 16], "thickness": 2.5, "preview_color": "#C080FF"},
    {"name": "blipGlow", "kind": "glow", "size": [24, 24], "preview_color": "#40C8FF"},
    {"name": "arrowTarget", "kind": "chevron", "size": [32, 20], "thickness": 4, "glow": 1.5, "preview_color": "#FFFFFF"},
    {"name": "arrowDamage", "kind": "arrow", "size": [20, 28], "glow": 1.5, "preview_color": "#FF2020"},
    {"name": "cornerTL", "kind": "bracket", "corner": "tl", "size": [24, 24], "thickness": 3, "preview_color": "#40C8FF"},
    {"name": "leadPip", "kind": "plus", "size": [16, 16], "thickness": 2, "preview_color": "#FFAA00"},
    {"name": "arcQuarter", "kind": "arc", "size": [64, 64], "begin": 0.55, "end": 0.95, "thickness": 6,
     "glow": 2, "preview_color": "#40C8FF"},
    {"name": "arcProfileSoft", "kind": "ellipse_profile", "size": [32, 8], "stops": [[0, 0], [0.3, 1], [0.7, 1], [1, 0]]},
]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('spec', nargs='?')
    ap.add_argument('--name', default='ui_custom_hud', help='texture name (no extension) = what Source/SourceResource say')
    ap.add_argument('-o', '--out', default='.')
    ap.add_argument('--into', help='existing .dds/.png to add shapes to (free space only); writes a NEW file --name')
    ap.add_argument('--ui', help='UI folder (with --into): rectangles referenced by any element are kept clear')
    ap.add_argument('--root', default='ui_root.ui')
    ap.add_argument('--shader', default='ui_shader_add', help="shader for the snippets ('' = default canvas shader)")
    ap.add_argument('--dxt5', action='store_true')
    ap.add_argument('--demo', action='store_true', help='use a built-in sample spec')
    a = ap.parse_args()
    if a.demo:
        spec = DEMO
        os.makedirs(a.out, exist_ok=True)
        json.dump(DEMO, open(os.path.join(a.out, 'artgen_demo_spec.json'), 'w'), indent=1)
    elif a.spec:
        spec = json.load(open(a.spec))
    else:
        ap.error('give SPEC.json or --demo')
    os.makedirs(a.out, exist_ok=True)
    shapes = spec['shapes']
    names = [s['name'] for s in shapes]
    if len(set(names)) != len(names):
        sys.exit('shape names must be unique')
    imgs, profiles = {}, {}
    for sp in shapes:
        im = draw_shape(sp)
        (profiles if sp['kind'] == 'ellipse_profile' else imgs)[sp['name']] = im

    rects = {}
    if imgs:
        if a.into:
            base = Image.open(a.into).convert('RGBA')
            used = []
            if a.ui:
                from uiinc import UITree
                from atlas import collect
                tree = UITree.load_root(a.ui, a.root)
                tex = os.path.splitext(os.path.basename(a.into))[0]
                used = [k for k in collect(tree, tex) if k]
            else:
                print('warning: --into without --ui: only painted pixels are kept clear', file=sys.stderr)
            pos = pack_into(base, imgs, used)
            atlas = base.copy()
        else:
            W, H, pos = pack_new(imgs)
            atlas = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        for n, (x, y) in pos.items():
            atlas.paste(imgs[n], (x, y))
            rects[n] = (x, y, x + imgs[n].width, y + imgs[n].height)
        write_dds(atlas, os.path.join(a.out, a.name + '.dds'), a.dxt5)
        atlas.save(os.path.join(a.out, a.name + '.png'))
        print(f'wrote {a.name}.dds {atlas.width}x{atlas.height} ({len(pos)} shapes' +
              (f', added to free space of {os.path.basename(a.into)})' if a.into else ')'))
    for n, im in profiles.items():
        tn = f'{a.name}_{n}'
        write_dds(im, os.path.join(a.out, tn + '.dds'), False)
        im.save(os.path.join(a.out, tn + '.png'))
        res = f'{a.shader}:{tn}' if a.shader else tn
        print(f"wrote {tn}.dds {im.width}x{im.height} (Ellipse texture: SourceResource='{res}'; u = inner->outer edge)")
    allimgs = dict(imgs, **profiles)
    sheet(allimgs, shapes, os.path.join(a.out, a.name + '_sheet.png'))
    open(os.path.join(a.out, a.name + '_styles.inc'), 'w').write(snippets(a.name, a.shader, rects, shapes))
    json.dump({'texture': a.name, 'rects': rects,
               'ellipse_textures': {n: f'{a.name}_{n}' for n in profiles}},
              open(os.path.join(a.out, a.name + '.json'), 'w'), indent=1)
    print(f'wrote {a.name}_sheet.png, {a.name}_styles.inc, {a.name}.json')


if __name__ == '__main__':
    main()
