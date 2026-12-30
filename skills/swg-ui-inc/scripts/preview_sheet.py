#!/usr/bin/env python3
"""
preview_sheet.py - render variants x game states into one labelled image for the user to pick from.

    preview_sheet.py --ui UI_DIR --tex TEX_DIR --scenario sc.json \
        --variant "Original=" \
        --variant "A: thicker shields=ui_hud_space_radar.inc=/tmp/a.inc" \
        --variant "B: green shields=ui_hud_space_radar.inc=/tmp/b.inc" \
        --state 'Full={}' --state 'Damaged={"ship":{"shield_front":0.3,"shield_back":0.0,"armor_back":0.5}}' \
        --target /HudSpace.radar --crop auto --zoom 2 -o sheet.png

--variant LABEL=NAME=PATH[;NAME=PATH...]   (empty after '=' means the original files)
--state   LABEL=JSON   merged (deep) into the scenario for that column
--highlight  boxes in magenta every area where a variant differs from the first row (put the original
             first) and prints the boxes; a variant with "NO visible change" in a state means the edit does
             not show there (overwritten at runtime, hidden, clipped, or the state does not use it).
Rows = variants, columns = states. --crop auto uses the union of everything drawn in EVERY cell,
so every cell shows the same screen region and moved/enlarged parts are not cut off.
"""
from __future__ import annotations

import argparse
import copy
import textwrap
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uiinc import UITree  # noqa: E402
from render import Renderer, Textures, Sim, remove_old_output  # noqa: E402


def deep_merge(a, b):
    out = copy.deepcopy(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def render_one(ui, tex, overrides, sc, targets, bg, no_ph):
    tree = UITree.load_root(ui, overrides=overrides)
    R = Renderer(tree, tex, tuple(sc.get('screen', [1920, 1080])), sc.get('scale', 1.0), sc.get('hud_opacity', 1.0))
    R.no_placeholders = no_ph
    Sim(R, sc).run()
    surf = R.render(targets, bg=bg or sc.get('background'))
    buf = np.frombuffer(surf.get_data(), np.uint8).reshape(R.H, surf.get_stride())[:, :R.W * 4].reshape(R.H, R.W, 4)
    im = Image.fromarray(np.stack([buf[..., 2], buf[..., 1], buf[..., 0]], -1).copy())
    return im, R


def change_boxes(a_img, b_img, thresh=24, grow=6, min_area=6):
    """Screen-pixel boxes where two renders differ (max channel difference > thresh), merged when close."""
    import numpy as np
    from PIL import ImageFilter
    A = np.asarray(a_img.convert('RGB')).astype(np.int16)
    B = np.asarray(b_img.convert('RGB')).astype(np.int16)
    if A.shape != B.shape:
        return [(0, 0, B.shape[1], B.shape[0])]
    m = (np.abs(A - B).max(axis=2) > thresh)
    if not m.any():
        return []
    mi = Image.fromarray((m * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(2 * grow + 1))
    mm = np.asarray(mi) > 0
    try:
        import cv2
        n, _, stats, _ = cv2.connectedComponentsWithStats(mm.astype(np.uint8), connectivity=8)
        boxes = [(int(x) + grow, int(y) + grow, int(x + w) - grow, int(y + h) - grow)
                 for x, y, w, h, area in stats[1:] if area >= min_area]
    except ImportError:          # one box around everything
        ys, xs = np.nonzero(m)
        boxes = [(int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)]
    return sorted(boxes, key=lambda b: (b[1], b[0]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ui', required=True)
    ap.add_argument('--tex', action='append', default=[])
    ap.add_argument('--scenario')
    ap.add_argument('--variant', action='append', default=[])
    ap.add_argument('--state', action='append', default=[])
    ap.add_argument('--target', action='append')
    ap.add_argument('--crop', default='auto')
    ap.add_argument('--pad', type=int, default=24)
    ap.add_argument('--zoom', type=float, default=1.0)
    ap.add_argument('--bg', default=None)
    ap.add_argument('--no-placeholders', action='store_true')
    ap.add_argument('--highlight', action='store_true',
                    help='box (magenta) every area where a variant differs from the FIRST variant (the original)')
    ap.add_argument('-o', '--out', required=True)
    a = ap.parse_args()
    remove_old_output(a.out)

    base = json.load(open(a.scenario or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'references', 'default.scenario.json')))
    variants = []
    for v in a.variant or ['Original=']:
        label, _, spec = v.partition('=')
        ov = {}
        for part in filter(None, spec.split(';')):
            name, _, path = part.partition('=')
            ov[name.lower()] = os.path.abspath(path)
        variants.append((label, ov))
    states = []
    for s in a.state or ['Default={}']:
        label, _, js = s.partition('=')
        states.append((label, json.loads(js or '{}')))
    targets = a.target or base.get('targets') or ['/HudSpace.ShipReticle', '/HudSpace.radar']
    tex = Textures(a.tex)

    full, crop = [], None
    for vl, ov in variants:
        row = []
        for sl, patch in states:
            sc = deep_merge(base, patch)
            im, R = render_one(a.ui, tex, ov, sc, targets, a.bg, a.no_placeholders)
            row.append((im, R))
        full.append(row)
    W0, H0 = full[0][0][1].W, full[0][0][1].H
    if a.crop == 'auto':          # union over EVERY variant and state, so moved/enlarged parts are not cut off
        rs = [r[2] for row in full for _, R in row for r in R.drawn if r[2][2] > 0 and r[2][3] > 0]
        x0 = max(0, min(r[0] for r in rs) - a.pad)
        y0 = max(0, min(r[1] for r in rs) - a.pad)
        x1 = min(W0, max(r[0] + r[2] for r in rs) + a.pad)
        y1 = min(H0, max(r[1] + r[3] for r in rs) + a.pad)
        crop = (int(x0), int(y0), int(x1), int(y1))
    elif a.crop:
        x, y, w, h = [int(t) for t in a.crop.split(',')]
        crop = (x, y, x + w, y + h)
    else:
        crop = (0, 0, W0, H0)
    cells, changes = [], []
    for i, row in enumerate(full):
        crow = []
        for j, (im, R) in enumerate(row):
            boxes = change_boxes(full[0][j][0], im) if (a.highlight and i > 0) else []
            c = im.crop(crop).convert('RGB')
            if boxes:
                d = ImageDraw.Draw(c)
                for (bx0, by0, bx1, by1) in boxes:
                    d.rectangle([bx0 - crop[0], by0 - crop[1], bx1 - crop[0], by1 - crop[1]], outline=(255, 0, 255), width=2)
                changes.append(f'{variants[i][0]} / {states[j][0]}: {len(boxes)} changed area(s) ' +
                               ', '.join(f'[{b[0]},{b[1]},{b[2] - b[0]}x{b[3] - b[1]}]' for b in boxes[:6]))
            elif a.highlight and i > 0:
                changes.append(f'{variants[i][0]} / {states[j][0]}: NO visible change in this state')
            if a.zoom != 1:
                c = c.resize((int(c.width * a.zoom), int(c.height * a.zoom)), Image.LANCZOS)
            crow.append(c)
        cells.append(crow)

    cw, ch = cells[0][0].size
    head, side, gap = 34, 230, 8
    W = side + len(states) * (cw + gap)
    H = head + len(variants) * (ch + gap)
    sheet = Image.new('RGB', (W, H), (24, 24, 28))
    d = ImageDraw.Draw(sheet)
    try:
        f = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 16)
    except OSError:
        f = ImageFont.load_default()
    for j, (sl, _) in enumerate(states):
        d.text((side + j * (cw + gap) + 6, 8), sl, fill=(230, 230, 230), font=f)
    for i, (vl, _) in enumerate(variants):
        y = head + i * (ch + gap)
        d.multiline_text((10, y + 8), '\n'.join(textwrap.wrap(vl, 22)), fill=(255, 220, 120), font=f)
        for j in range(len(states)):
            sheet.paste(cells[i][j], (side + j * (cw + gap), y))
    sheet.save(a.out)
    if tex.missing:
        print('missing textures: ' + ', '.join(sorted(tex.missing)))
    print(f'wrote {a.out} ({W}x{H}); crop {crop}')
    for line in changes:
        print('  ' + line)


if __name__ == '__main__':
    main()
