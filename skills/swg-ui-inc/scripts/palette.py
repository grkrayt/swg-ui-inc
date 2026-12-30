#!/usr/bin/env python3
"""
palette.py - inspect SWG UI palettes, find which elements use an entry, and identify a player's palette
from a screenshot.

    palette.py --ui UI_DIR list [--ground]
    palette.py --ui UI_DIR show NAME [--ground] [-o swatches.png]
    palette.py --ui UI_DIR users ENTRY [--ground]          elements whose Pal* property names ENTRY
    palette.py --ui UI_DIR match --shot shot.png --sample X,Y,W,H[=entry] [--sample ...] [--ground]
    palette.py --ui UI_DIR match --color '#94D5D5=text1' --color '#FEE11A=contrast1'

How palettes work (format.md 8c): the root page's palette (player Options) is
/Styles.space.palette.<name> in space (palettes without SpaceEnabled fall back to Alpha_Blue) and
/Styles.palette.<name> on the ground. Elements with PalColor / PalText / PalBgTint ... = entry get that
entry's colour, overwriting Color / TextColor / BackgroundTint. Entries may name other entries.

match: each sample is the brightest 20% of the pixels in a screenshot rectangle (text strokes, icons).
With '=entry' the sample is compared with that entry in every palette; without it, with the palette's
nearest entry (weaker evidence). Palettes are ranked by mean colour distance (0 = identical; under ~12 is
a confident match). Sample texts or icons you know are palette-driven: e.g. the space target panel's
labels (text1) and percent values (contrast1).

To change a colour: edit the entry in ui_styles.inc with uiinc.py (it changes every element using it, in
that palette only; repeat per palette the user may use), or point the element's Pal* at another entry.
"""
from __future__ import annotations

import argparse
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uiinc import UITree  # noqa: E402


def palettes(tree: UITree, ground: bool):
    folder = tree.resolve('/styles.palette' if ground else '/styles.space.palette')
    out = []
    if folder is None:
        return out
    for c in folder.named_children():
        if c.tag == 'Palette':
            raw = {a.name.lower(): (a.name, a.value) for a in c.attrs if a.name.lower() != 'name'}
            out.append((c.name, raw))
    return out


def resolve(raw, key, depth=0):
    v = raw.get(key.lower(), (None, None))[1]
    while v is not None and not v.startswith('#') and depth < 12:
        v = raw.get(v.lower(), (None, None))[1]
        depth += 1
    return v if v and re.fullmatch(r'#[0-9A-Fa-f]{6}', v) else None


def rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def sample(shot, rect):
    import numpy as np
    x, y, w, h = rect
    a = np.asarray(shot.convert('RGB').crop((x, y, x + w, y + h))).reshape(-1, 3).astype(float)
    a = a[a.max(1) > 90]
    if len(a) == 0:
        return None
    s = a.sum(1)
    b = a[s >= np.percentile(s, 80)]
    return tuple(int(round(v)) for v in b.mean(0))


PAL_PROPS = re.compile(r'^pal(color|bgcolor|bgtint|text|textcolor|pie|normalicon|normaltext|hovericon|hovertext|'
                       r'activatedicon|activatedtext|selectedicon|selectedtext|disabledicon|disabledtext|target|target2)$')


def main():
    import signal
    if hasattr(signal, 'SIGPIPE'):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ui', required=True)
    ap.add_argument('--root', default='ui_root.ui')
    sp = ap.add_subparsers(dest='cmd', required=True)
    p = sp.add_parser('list'); p.add_argument('--ground', action='store_true')
    p = sp.add_parser('show'); p.add_argument('name'); p.add_argument('--ground', action='store_true'); p.add_argument('-o')
    p = sp.add_parser('users'); p.add_argument('entry'); p.add_argument('--ground', action='store_true')
    p = sp.add_parser('match'); p.add_argument('--shot'); p.add_argument('--sample', action='append', default=[])
    p.add_argument('--color', action='append', default=[]); p.add_argument('--ground', action='store_true')
    a = ap.parse_args()
    tree = UITree.load_root(a.ui, a.root)
    pals = palettes(tree, a.ground)
    if not pals:
        sys.exit('no palettes found (is ui_styles.inc in the UI folder?)')

    if a.cmd == 'list':
        keys = ['text1', 'contrast1', 'contrast2', 'icondefault']
        print(f"{'palette':20} {'SpaceEnabled':12} " + ' '.join(f'{k:11}' for k in keys))
        for name, raw in pals:
            se = raw.get('spaceenabled', (None, '-'))[1]
            print(f'{name:20} {se:12} ' + ' '.join(f'{(resolve(raw, k) or "-"):11}' for k in keys))
        print(f'{len(pals)} palettes; entries per palette: {len(pals[0][1])}')

    elif a.cmd == 'show':
        raw = next((r for n, r in pals if n.lower() == a.name.lower()), None)
        if raw is None:
            sys.exit(f"no palette '{a.name}'. Known: {', '.join(n for n, _ in pals)}")
        rows = [(orig, val, resolve(raw, k)) for k, (orig, val) in sorted(raw.items()) if k != 'spaceenabled']
        for orig, val, res in rows:
            print(f'{orig:24} {val:12} {res or ""}')
        if a.o:
            from PIL import Image, ImageDraw, ImageFont
            cols = 3
            rh, cw = 26, 330
            H = rh * ((len(rows) + cols - 1) // cols) + 10
            im = Image.new('RGB', (cw * cols + 10, H), (20, 22, 26))
            d = ImageDraw.Draw(im)
            try:
                f = ImageFont.truetype('DejaVuSans.ttf', 13)
            except OSError:
                f = ImageFont.load_default()
            for i, (orig, val, res) in enumerate(rows):
                x, y = 6 + (i % cols) * cw, 6 + (i // cols) * rh
                if res:
                    d.rectangle([x, y + 2, x + 36, y + rh - 6], fill=rgb(res))
                d.text((x + 44, y + 4), f'{orig} {res or val}', fill=(220, 225, 230), font=f)
            im.save(a.o)
            print(f'wrote {a.o}')

    elif a.cmd == 'users':
        ent = a.entry.lower()
        n_found = 0
        for uf in tree.files.values():
            if uf is None:
                continue
            for n in uf.iter():
                for at in n.attrs:
                    if PAL_PROPS.match(at.name.lower()) and at.value.lower() == ent:
                        fp = tree.full_path(n) or f'{os.path.basename(uf.path)}:{n.path()}'
                        space = fp.lower().startswith(('/hudspace', '/styles.space'))
                        if space == (not a.ground) or fp.startswith(os.path.basename(uf.path)):
                            print(f'{at.name:16} {fp}  ({os.path.basename(uf.path)})')
                            n_found += 1
        print(f'{n_found} element(s) use {a.entry}' + (' (space)' if not a.ground else ' (ground)'))

    elif a.cmd == 'match':
        samples = []
        if a.sample:
            if not a.shot:
                sys.exit('--sample needs --shot')
            from PIL import Image
            shot = Image.open(a.shot)
            for s in a.sample:
                r, _, ent = s.partition('=')
                c = sample(shot, [int(v) for v in r.split(',')])
                if c is None:
                    print(f'sample {r}: no bright pixels, skipped')
                    continue
                samples.append((c, ent or None, r))
        for s in a.color:
            c, _, ent = s.partition('=')
            samples.append((rgb(c), ent or None, c))
        if not samples:
            sys.exit('give --sample or --color')
        for c, ent, src in samples:
            print(f"sample {src}: #{c[0]:02X}{c[1]:02X}{c[2]:02X}" + (f' (expected entry {ent})' if ent else ''))
        ranking = []
        for name, raw in pals:
            ds, why = [], []
            allcols = {k: resolve(raw, k) for k in raw if k != 'spaceenabled'}
            for c, ent, src in samples:
                if ent:
                    v = resolve(raw, ent)
                    d = dist(c, rgb(v)) if v else 999
                    why.append(f'{ent}={v}')
                else:
                    best = min(((dist(c, rgb(v)), k) for k, v in allcols.items() if v), default=(999, '-'))
                    d = best[0]
                    why.append(f'~{best[1]}')
                ds.append(d)
            ranking.append((sum(ds) / len(ds), name, why))
        ranking.sort()
        for score, name, why in ranking[:8]:
            print(f'{score:7.1f}  {name:20} {" ".join(why)}')
        best = ranking[0]
        conf = 'confident' if best[0] < 12 and (len(ranking) < 2 or ranking[1][0] - best[0] > 8) else 'uncertain'
        print(f'best match: {best[1]} ({conf})')


if __name__ == '__main__':
    main()
