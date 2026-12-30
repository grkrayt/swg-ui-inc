#!/usr/bin/env python3
"""
atlas.py - map a UI texture atlas: which element uses which rectangle, and what is unused.

    atlas.py --ui UI_DIR --tex TEX_DIR ui_space_hud [--under /HudSpace] [--zoom 2] -o atlas.png [--json atlas.json]
    atlas.py --ui UI_DIR --tex TEX_DIR ui_space_hud --find 474,282   (who uses the pixel at x,y?)

Draws the texture (alpha over a checkerboard), outlines every SourceRect that
references it (Image SourceResource, ImageStyle Source, FontCharacter
SourceFile), numbers them with a legend, and tints in magenta any painted
pixels that NO rectangle covers - candidate shapes you can reuse (new blip,
arrow or icon) without adding a texture. Mirrored rects (right < left) are
drawn dashed-style with an 'm' suffix.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uiinc import UITree  # noqa: E402
from render import Textures, ints, split_resource  # noqa: E402

PALETTE = [(255, 80, 80), (80, 200, 255), (255, 210, 60), (120, 255, 120), (255, 120, 255),
           (255, 160, 60), (160, 160, 255), (60, 255, 220), (255, 255, 255), (200, 120, 255)]


def collect(tree: UITree, tex: str, under: str = None):
    tex = tex.lower()
    refs = {}
    for uf in tree.files.values():
        if uf is None:
            continue
        for n in uf.iter():
            src = n.get('SourceResource') or n.get('Source') or n.get('SourceFile')
            if not src:
                continue
            _, t = split_resource(src)
            if (t or '').lower() != tex:
                continue
            if n.tag == 'Ellipse':
                continue           # ellipses use the whole texture per segment
            path = tree.full_path(n) if _attached(tree, n) else f'{os.path.basename(n.file.path)}:{n.path()}'
            if under and not path.lower().startswith(under.lower()):
                continue
            r = ints(n.get('SourceRect'), 4)
            key = tuple(r) if r else None
            refs.setdefault(key, []).append((path, n.tag))
    return refs


def _attached(tree, n):
    while n.parent is not None:
        n = n.parent
    return n is tree.root


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ui', required=True)
    ap.add_argument('--tex', action='append', default=[])
    ap.add_argument('texture', help="texture name without extension, e.g. ui_space_hud")
    ap.add_argument('--under', help='only references below this UI path (e.g. /HudSpace or /Styles.space)')
    ap.add_argument('--zoom', type=float, default=2.0)
    ap.add_argument('--find', help='x,y: list the rectangles containing this texel')
    ap.add_argument('--json')
    ap.add_argument('-o', '--out')
    a = ap.parse_args()

    tree = UITree.load_root(a.ui)
    refs = collect(tree, a.texture, a.under)
    if a.find:
        x, y = [int(v) for v in a.find.split(',')]
        for r, users in refs.items():
            if r and min(r[0], r[2]) <= x < max(r[0], r[2]) and min(r[1], r[3]) <= y < max(r[1], r[3]):
                print(f'{r}: ' + '; '.join(f'{p} ({t})' for p, t in users))
        return
    arr = Textures(a.tex).get(a.texture)
    if arr is None:
        sys.exit(f'texture {a.texture} not found in {a.tex}')
    H, W = arr.shape[:2]
    covered = np.zeros((H, W), bool)
    for r in refs:
        if r:
            x0, x1 = sorted((r[0], r[2]))
            y0, y1 = sorted((r[1], r[3]))
            covered[max(0, y0):min(H, y1), max(0, x0):min(W, x1)] = True
    painted = arr[..., 3] > 0.08
    unused = painted & ~covered

    z = a.zoom
    chk = np.zeros((H, W, 3), np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    chk[...] = np.where((((xx // 8) + (yy // 8)) % 2 == 0)[..., None], 0.10, 0.16)
    al = arr[..., 3:4]
    img = arr[..., :3] * al + chk * (1 - al)
    img[unused] = img[unused] * 0.4 + np.array([1.0, 0.0, 1.0]) * 0.6
    base = Image.fromarray((img * 255).astype(np.uint8)).resize((int(W * z), int(H * z)), Image.NEAREST)
    n_items = len([r for r in refs if r])
    rows = max(20, (max(base.height, 600) - 50) // 14)
    ncols = max(1, -(-n_items // rows))
    legend_w = 20 + 430 * ncols
    sheet = Image.new('RGB', (base.width + legend_w, max(base.height, 600)), (18, 18, 22))
    sheet.paste(base, (0, 0))
    d = ImageDraw.Draw(sheet)
    try:
        f = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 11)
        fb = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 12)
    except OSError:
        f = fb = ImageFont.load_default()
    items = sorted([r for r in refs if r and r[0] != r[2] and r[1] != r[3]], key=lambda r: (min(r[1], r[3]), min(r[0], r[2])))
    out = []
    lx = base.width + 10
    d.text((lx, 6), f'{a.texture}: {len(items)} rects, {sum(len(v) for v in refs.values())} users'
                    f'{" under " + a.under if a.under else ""}', fill=(255, 255, 255), font=fb)
    d.text((lx, 22), 'magenta = painted but unreferenced', fill=(255, 100, 255), font=f)
    for i, r in enumerate(items, 1):
        col = PALETTE[i % len(PALETTE)]
        x0, x1 = sorted((r[0], r[2]))
        y0, y1 = sorted((r[1], r[3]))
        mir = r[2] < r[0] or r[3] < r[1]
        d.rectangle([x0 * z, y0 * z, x1 * z - 1, y1 * z - 1], outline=col, width=1)
        d.text((x0 * z + 1, y0 * z), f'{i}{"m" if mir else ""}', fill=col, font=f)
        users = refs[r]
        uniq = sorted(set(p for p, _ in users))
        label = uniq[0].split('.')[-2:] if '.' in uniq[0] else [uniq[0]]
        dup = len(users) - len(uniq)
        txt = (f'{i:3} {r[0]},{r[1]},{r[2]},{r[3]}  {".".join(label)}'
               + (f' x{users.count(users[0])}' if dup and len(uniq) == 1 else '')
               + (f' +{len(uniq) - 1} more' if len(uniq) > 1 else ''))
        ly = 40 + 14 * ((i - 1) % rows)
        d.text((lx + 430 * ((i - 1) // rows), ly), txt[:70], fill=col, font=f)
        out.append({'n': i, 'rect': list(r), 'mirrored': mir, 'users': [{'path': p, 'type': t} for p, t in users]})
    if a.out:
        sheet.save(a.out)
        print(f'wrote {a.out}')
    if a.json:
        json.dump({'texture': a.texture, 'size': [W, H], 'rects': out,
                   'whole_texture_users': [{'path': p, 'type': t} for p, t in refs.get(None, [])]}, open(a.json, 'w'), indent=1)
        print(f'wrote {a.json}')
    print(f'{len(items)} distinct rectangles; {int(unused.sum())} painted texels not referenced')


if __name__ == '__main__':
    main()
