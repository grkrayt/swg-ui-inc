#!/usr/bin/env python3
"""
index.py - generate a per-element reference for a .inc file (or a subtree).

    index.py --ui UI_DIR FILE.inc [--path /HudSpace.radar] [--scenario sc.json]
             [--tex TEX_DIR] [--max-depth N] [-o out.md]

For every element: path, type, line, authored Location/Size, packing, the
on-screen rectangle at the scenario's resolution/scale, default visibility,
textures (shader:texture + rect) and styles, colour, and WHO USES IT:
  * CodeData bindings that point at it (key -> owner page)
  * C++ mediator lookups that resolve to it (class, lookup name, type,
    required/optional, source line) from references/codedata_contracts.json
  * behaviour notes from references/behaviour_notes.json
    (what the code does to it at runtime: SetPercent, SetVisible, rotation...)
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uiinc import UITree, unescape_value  # noqa: E402
from validate import Schema, evaluate, load_contracts  # noqa: E402
from render import Renderer, Textures, Sim, split_resource  # noqa: E402

REF = os.path.join(os.path.dirname(HERE), 'references')


def line_of(n):
    """1-based line number; counts CRLF, CR and LF breaks (SWG files mix all three)."""
    t = n.file.text[:n.start]
    return t.count('\r\n') + (t.count('\r') - t.count('\r\n')) + (t.count('\n') - t.count('\r\n')) + 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ui', required=True)
    ap.add_argument('file')
    ap.add_argument('--path', help='only this subtree (absolute UI path)')
    ap.add_argument('--scenario')
    ap.add_argument('--tex', action='append', default=[])
    ap.add_argument('--max-depth', type=int, default=99)
    ap.add_argument('--skip', action='append', default=[], help='skip subtrees whose name matches (e.g. images)')
    ap.add_argument('-o')
    a = ap.parse_args()

    sc = json.load(open(a.scenario or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'references', 'default.scenario.json')))
    tree = UITree.load_root(a.ui)
    schema = Schema()
    contracts = load_contracts()
    mmap = json.load(open(os.path.join(REF, 'mediator_map.json')))
    notes_path = os.path.join(REF, 'behaviour_notes.json')
    notes = json.load(open(notes_path)) if os.path.exists(notes_path) else {}

    screen = sc.get('screen', [1920, 1080])
    R = Renderer(tree, Textures(a.tex), tuple(screen), sc.get('scale', 1.0))
    Sim(R, sc).run()

    # who uses what
    used_by = {}
    for r in evaluate(tree, schema, contracts, mmap):
        if r['status'] == 'ok' and r['found']:
            p = r['found'].split(' ', 1)[1]
            used_by.setdefault(p, []).append(
                f"C++ {r['class']} looks up {r['type'][3:]} \"{r['name']}\" "
                f"({'optional' if r['optional'] else 'REQUIRED'}, {r['src']})")
            key = f"{r['class']}:{r['name']}"
            if key in notes:
                used_by[p].append('runtime: ' + notes[key])
    for key, uf in tree.files.items():
        if uf is None:
            continue
        for n in uf.iter():
            if n.tag == 'Data' and n.name == 'CodeData' and n.parent is not None:
                for at in n.attrs:
                    if at.name == 'Name':
                        continue
                    t = tree.resolve(unescape_value(at.value), n.parent)
                    if t is not None:
                        used_by.setdefault(tree.full_path(t), []).append(
                            f"CodeData key \"{at.name}\" on {tree.full_path(n.parent)}")

    fname = os.path.basename(a.file).lower()
    uf = tree.files.get(fname)
    if uf is None:
        sys.exit(f'{fname} is not loaded from ui_root.ui in {a.ui}')
    roots = [tree.resolve(a.path)] if a.path else uf.roots
    out = [f'# {os.path.basename(a.file)}', '',
           f'Screen {screen[0]}x{screen[1]}, UI scale {sc.get("scale", 1.0)}. Rect = on-screen x,y,w,h in pixels '
           f'after packing (runtime state from the scenario applied). Children are listed in file order; '
           f'the FIRST child is drawn ON TOP.', '']

    def rec(n, d):
        if n is None or d > a.max_depth:
            return
        if n.tag == 'include':
            for c in n.children:
                rec(c, d)
            return
        if any(s.lower() == n.name.lower() for s in a.skip):
            return
        full = tree.full_path(n)
        is_w = schema.isa(n.tag, 'TUIWidget')
        if n.tag == 'Data' and n.name == 'CodeData':
            out.append(f'{"  " * d}- CodeData: ' + ', '.join(f'`{x.name}`→`{x.value}`' for x in n.attrs if x.name != 'Name'))
            return
        bits = []
        if is_w:
            rect = R.screen_rect(n)
            bits.append(f'rect {", ".join(str(int(round(v))) for v in rect)}')
            for k in ('Location', 'Size', 'PackLocation', 'PackSize', 'MinimumSize', 'MaximumSize'):
                if n.get(k):
                    bits.append(f'{k}={n.get(k)}')
            if n.get('Visible') and n.get('Visible').lower() == 'false':
                bits.append('**hidden by default**')
            for k in ('Rotation', 'Opacity', 'Color', 'BackgroundOpacity', 'ArcBegin', 'ArcEnd', 'Thickness',
                      'ThicknessOuter', 'InnerRadiusColor', 'Font', 'TextColor', 'LocalText'):
                if n.get(k):
                    bits.append(f'{k}={n.get(k)}')
            for k in ('PalColor', 'PalBgColor', 'PalBgTint', 'PalText'):
                if n.get(k):
                    c = R.palette.get(n.get(k).lower())
                    bits.append(f'{k}={n.get(k)} (palette {R.palette_name}: {c or "no such entry"} '
                                f'overrides {"Color" if k == "PalColor" else "BackgroundColor" if k == "PalBgColor" else "BackgroundTint" if k == "PalBgTint" else "TextColor"})')
            for k in ('OnShowEffector', 'OnEnableEffector', 'OnHideEffector', 'OnDisableEffector'):
                if n.get(k):
                    bits.append(f'{k}={n.get(k)}')
            sh, tx = split_resource(n.get('SourceResource'))
            if tx:
                bits.append(f'texture `texture/{tx}.dds`' + (f' (shader {sh}: {"additive" if "add" in sh else "alpha"})' if sh else '')
                            + (f' rect {n.get("SourceRect")}' if n.get('SourceRect') else ''))
            for k in ('Style', 'RStyleDefault', 'Icon'):
                if n.get(k):
                    s = tree.resolve(unescape_value(n.get(k)), n)
                    extra = ''
                    if s is not None and s.tag == 'ImageStyle':
                        extra = f' → texture `{s.get("Source")}` rect {s.get("SourceRect")}'
                    bits.append(f'{k}={n.get(k)}{extra}')
        elif n.tag in ('ImageStyle',):
            bits.append(f'Source={n.get("Source")} SourceRect={n.get("SourceRect")}')
        out.append(f'{"  " * d}- **{n.name or "(unnamed)"}** `{n.tag}` line {line_of(n)} — ' + '; '.join(bits))
        for u in used_by.get(full, []):
            out.append(f'{"  " * d}  - {u}')
        for c in n.children:
            rec(c, d + 1)

    for r in roots:
        rec(r, 0)
    txt = '\n'.join(out) + '\n'
    if a.o:
        open(a.o, 'w', encoding='utf-8').write(txt)
        print(f'wrote {a.o} ({len(out)} lines)')
    else:
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')      # Windows consoles may use a code page without the arrows
        print(txt)


if __name__ == '__main__':
    main()
