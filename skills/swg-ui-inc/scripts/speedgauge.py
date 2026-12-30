#!/usr/bin/env python3
"""
speedgauge.py - make the fill of the space HUD's speed gauge end exactly under its throttle tick.

Why: the client divides the speed by the engine's maximum, which leaves out the factor for open wings (about 0.95).
With open wings the stock fill therefore stops 5 % of the arc short of the tick at full throttle, on ships without
wings it does not. A script can read neither the fill level nor the maximum nor the wings, only the number, the
tick (2 decimals) and whether there is an overcharge. So this script does not use the client's fill level. It learns
'full', the speed this ship reaches at full throttle (speed / throttle whenever both are steady), and draws a fill of
its own while the client's is hidden:
    end of the fill = ArcBegin + span x speed / full, never beyond the span.
The client's own fill is shown until 'full' is known, during an overcharge, and for crew who are not the pilot (their
client has no throttle, the tick stands at the start). shapes.md section 4 has the rules.

The script never writes a property the client reads: ArcBegin and ArcEnd of the gauge give the tick its place, and a
script that runs for every drawn frame also runs after the drawing while a mouse cursor is on screen (format.md 8e).

CLI:
    speedgauge.py --ui UI_DIR [--band BEGIN END] [--tick inside|centred] [FILE.inc=EDITED.inc ...] -o OUT_DIR
        Reads the gauge from the CodeData of --gauge (default /HudSpace.ShipReticle.Gauges.SpeedGauge) and writes the
        changed files into OUT_DIR. --band: the angles of the visible empty band; default: the gauge's angles in the file.
        inside: the tick stays inside the band (gauge half a tick shorter at both ends). centred: as in the stock HUD.
    speedgauge.py --print BEGIN END BAND_END     only the script, for a gauge with these exact angles

Library: script(begin, end, band_end) -> (lines, constants); add(tree, ...) -> {file key: UIFile} with the edits done.

What it adds beside the gauge: 'turn' with the ellipse 'fill', 'foot' (still piece at the start), 'cap' (end piece for an
overcharge), and as the last child 'script', a page of 8 x 8 units on the band that holds the script and its memory.
Exact angles go into the OnShow of every crosshair Image, once, before the gauge is first calculated.

Needs a round, even-sized gauge Ellipse whose angles grow (ArcBegin < ArcEnd), with tick and overdrive in the same page.
Tested on a flight model with a mouse cursor (selftest.py), not yet confirmed in game. Validate and preview the result;
for the preview give the scenario "drawings": 120, because the script needs some drawings to learn 'full'.
"""
from __future__ import annotations

import argparse
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from uiinc import UITree, escape_value, unescape_value  # noqa: E402

HALF_TICK = 0.0075
# hidden pages used as whole numbers 0..MaximumSize
COUNTERS = {'v': 0, 'last': 0, 'prev': 0, 'n': 0, 'was': 0, 'm': 0, 'eq': 120, 'gap': 30, 'ch': 2, 'fr': 1, 'ok': 1, 'new': 1,
            'want': 0, 'goal': 0, 'full': 0, 'x': 0, 'c': 0, 'd': 0, 'on': 1}
NEW = ('turn', 'foot', 'cap', 'script')


def f32(x):
    return struct.unpack('f', struct.pack('f', x))[0]


def tick_text(begin, end, throttle):
    """What a script reads from the tick's ArcBegin and ArcEnd: CuiArcGuage's 32-bit result with 2 decimals."""
    t = f32(f32(begin) + f32(f32(f32(end) - f32(begin)) * f32(throttle)))
    return '%0.2f' % f32(t - f32(HALF_TICK)), '%0.2f' % f32(t + f32(HALF_TICK))


def safe_end(end):
    """The end is moved by 0.0001 turn if the tick at full throttle would sit where 2 decimals can fall either way
    (0.6525 - 0.0075 = 0.645): the script must recognise full throttle."""
    f = (end - HALF_TICK) * 100 % 1
    return round(end + 0.0001, 6) if abs(f - 0.5) < 0.005 else end


def script(begin, end, band_end, text='parent.parent.parent.text.LocalText', gauge='gauge', tick='tick', over='overdrive',
           cap=False):
    """-> (lines for the page 'run', {what: number}). 'run' stands in a page of its own beside the gauge, so
    parent.X is a helper page and parent.parent.X an element of the gauge.
    cap: there is an ellipse 'cap' for the last half tick of the band during an overcharge."""
    if not 0 <= begin < end <= band_end:
        raise ValueError('needs 0 <= ArcBegin < ArcEnd <= end of the band')
    span = end - begin

    def up(x):                      # round half up
        return math.floor(x + 0.5 + 1e-9)
    b2, n1, x1, b1 = up(2000 * begin), up(2000 * span), up(1000 * span), up(1000 * begin)
    n0 = max(0, sum(round(float(v) * 1000) for v in tick_text(begin, end, 0)) - b2)
    top = float(tick_text(begin, end, 1)[0])
    first = math.ceil(begin * 100 - 1e-6) + 1        # hundredths where 'fill' begins
    # crew: the client's fill reaches begin + 1.005 span at full speed; turn it by what is missing to the end of the band
    crew = max(0.0, round(band_end - begin - 1.005 * span, 4)) if band_end - end > 1e-3 else 0.0
    k = {'first': first / 100, 'crew': crew, 'zero': n0 + 10, 'n1': n1}
    G, T, O, P = f'parent.parent.{gauge}', f'parent.parent.{tick}', f'parent.parent.{over}.visible', 'parent.parent.'

    def s(name):
        return f'parent.{name}.SizeX'
    reg = 'parent.reg.Thickness'
    at_zero = f'{s("n")} < {n0 + 10}'
    L = ['# read the number and the tick',
         f'{s("v")}={text}',
         f'{s("n")}={T}.ArcBegin * 1000',
         f'{s("m")}={T}.ArcEnd * 1000',
         f'{s("n")}={s("n")} + {s("m")}',
         f'{s("n")}={s("n")} - {b2}',
         '# steady: the number has stood still for 3 x the last pause between two changes (gap) and 5 runs more.',
         '# ch: 1 = changed, 2 = jumped back to the value before: do not start again, but wait for the longest time',
         f'{s("eq")}={s("eq")} + 1',
         f'{s("ch")}=0',
         f'{s("v")} != {s("last")} ? {s("ch")}=1',
         f'{s("ch")} == 1 && {s("v")} == {s("prev")} ? {s("ch")}=2',
         f'{s("ch")} > 0 ? {s("prev")}={s("last")}',
         '# fr: 1 = throttle changed, so the pause up to the next change of the number is cut short and says nothing',
         f'{s("ch")} == 1 ? {s("gap")}={s("eq")}',
         f'{s("ch")} == 2 || {s("fr")} == 1 || {s("n")} != {s("was")} ? {s("gap")}=30',
         f'{s("ch")} == 1 ? {s("fr")}=0',
         f'{s("n")} != {s("was")} ? {s("fr")}=1',
         f'{s("ch")} == 1 || {s("n")} != {s("was")} ? {s("eq")}=0',
         f'{s("ok")}=0',
         f'{O} != true && {s("n")} > {up(0.2 * n1)} && {s("v")} > 20 ? {s("ok")}=1',
         f'{s("eq")} < {s("gap")} * 3 + 6 ? {s("ok")}=0',
         '# forget full: new flight, too fast for it, damaged, somebody else is flying',
         f'{s("new")} > 0 && {s("v")} != {s("last")} ? {s("full")}=0',
         f'{s("v")} != {s("last")} ? {s("new")}=0',
         f'{O} != true && {s("v")} * 100 > {s("full")} * 115 ? {s("full")}=0',
         f'{O} == true && {s("full")} > {s("v")} ? {s("full")}=0',
         f'{at_zero} && {s("v")} > {s("last")} ? {s("full")}=0',
         f'{at_zero} && {s("v")} > 20 && {s("eq")} > {s("gap")} * 3 + 5 ? {s("full")}=0',
         f'{s("full")} == 0 ? {s("goal")}=0',
         f'{s("last")}={s("v")}',
         f'{s("was")}={s("n")}',
         '# learn: want = speed / throttle, exact at full throttle; keep the old goal while it fits the tick',
         f'{reg}={s("v")} * {n1}',
         f'{s("want")}={reg} / {s("n")}',
         f'{T}.ArcBegin > {top - 0.01:.2f} ? {s("want")}={s("v")}',
         f'{reg}={reg} / {s("goal")}',
         f'{reg} > {s("n")} - 6 && {reg} < {s("n")} + 6 && {T}.ArcBegin < {top:.2f} ? {s("want")}={s("goal")}',
         f'{T}.ArcBegin > {top - 0.01:.2f} && {reg} > {n1 - 3} && {s("v")} < {s("goal")} ? {s("want")}={s("goal")}',
         f'{s("ok")} == 1 && {s("goal")} == 0 ? {s("full")}={s("want")}',
         f'{s("ok")} == 1 ? {s("goal")}={s("want")}',
         f'{s("ok")} == 1 && {s("full")} > {s("goal")} * 1.3 ? {s("full")}={s("goal")} * 1.3',
         '# full moves to goal by a quarter of the difference per run']
    for a, b, sign in (('full', 'goal', '-'), ('goal', 'full', '+')):
        L += [f'{s("m")}=0',
              f'{s(a)} > {s(b)} ? {s("m")}={s(a)} - {s(b)}',
              f'{s("m")}={s("m")} * 0.25',
              f'{s(a)} > {s(b)} ? {s("full")}={s("full")} {sign} {s("m")}',
              f'{s(a)} > {s(b)} ? {s("full")}={s("full")} {sign} 1']
    L += ['# length of the fill in 1/1000 turn, split into hundredths (ArcEnd) and thousandths (Rotation)',
          f'{reg}={s("v")} * {x1}',
          f'{s("x")}={reg} / {s("full")}',
          f'{s("x")} > {x1} ? {s("x")}={x1}',
          f'{s("on")}=0',
          f'{s("full")} > 0 && {O} != true && {s("x")} > {up(first * 10 - 1000 * begin + 10)} ? {s("on")}=1',
          f'{s("x")}={s("x")} + {b1}',
          f'{s("c")}={s("x")} * 0.1',
          f'{s("m")}={s("c")} * 10',
          f'{s("d")}={s("x")} - {s("m")}',
          '# either the fill of the client or our own',
          f'{G}.visible={s("on")} != 1',
          f'{P}turn.visible={s("on")} == 1',
          f'{P}turn.fill.ArcEnd={s("c")} * 0.01',
          f'{s("on")} != 1 ? {P}foot.ArcEnd={begin:.6g}']
    if crew:
        L += [f'{G}.Rotation=0.000',
              f'{at_zero} && {O} != true ? {G}.Rotation={crew:.4f}',
              f'{s("on")} != 1 && {at_zero} && {O} != true ? {P}foot.ArcEnd={begin + crew:.4f}']
    for d in range(10):
        L += [f'{s("d")} == {d} ? {P}turn.Rotation=0.00{d}',
              f'{s("on")} == 1 && {s("d")} == {d} ? {P}foot.ArcEnd={(first * 10 + d) / 1000:.3f}']
    if cap:
        L += [f'{P}cap.ArcBegin={end:.6g}', f'{P}cap.visible={O}']
    return L, k


REPEAT = ['SizeX=3', 'parent.flip.visible=true', 'parent.flip.visible=false']


def _page(name, **attrs):
    inner = attrs.pop('inner', None)
    a = '\n'.join(f"\t{k}='{escape_value(v)}'" for k, v in sorted({'Name': name, **attrs}.items()))
    if not inner:
        return f'<Page\n{a}\n/>'
    out = [f'<Page\n{a}\n>']
    for block in inner:                       # indent the markup, never the lines inside a value
        inside = False
        for line in block.split('\n'):
            out.append(line if inside else '\t' + line)
            inside ^= line.count("'") % 2 == 1
    return '\n'.join(out + ['</Page>'])


def _pair(lines):
    return [_page('run', GetsInput='false', OnSizeChanged='\n'.join(REPEAT + lines), PackSize='1,f', Size='3,3'),
            _page('flip', GetsInput='false', Size='3,3', Visible='false')]


def _copy_of(ellipse, name, **attrs):
    keep = {a.name: unescape_value(a.value) for a in ellipse.attrs
            if not a.name.lower().startswith('on') and a.name.lower() != 'visible'}
    keep.update({'Name': name, 'GetsInput': 'false', **attrs})
    lines = '\n'.join(f"\t{k}='{escape_value(v)}'" for k, v in sorted(keep.items(), key=lambda i: i[0].lower()) if v is not None)
    return f'<Ellipse\n{lines}\n/>'


def _rel(frm, to):
    """Path from page frm to widget to, with 'parent.' steps."""
    def chain(n):
        out = []
        while n is not None:
            if n.tag != 'include':
                out.append(n)
            n = n.parent
        return out
    a, b = chain(frm), chain(to)
    ups = next(i for i, n in enumerate(a) if any(n is m for m in b))
    down = b[:next(i for i, m in enumerate(b) if m is a[ups])]
    return '.'.join(['parent'] * ups + [m.name for m in reversed(down)])


def _crosshairs(tree, gauge_page):
    """The Images (or Ellipses) in the page that CodeData 'Reticles' names, on the gauge's page or above it."""
    p = gauge_page
    while p is not None:
        for c in p.named_children():
            if c.tag == 'Data' and c.name.lower() == 'codedata' and c.get('Reticles'):
                box = tree.resolve(unescape_value(c.get('Reticles')), p)
                return [i for i in box.named_children() if i.tag in ('Image', 'Ellipse')] if box is not None else []
        p = p.parent
    return []


def _on_band(home, g, turn):
    """Location of the 8 x 8 script page: the middle of the band, kept inside the page."""
    def two(n, a, d='0,0'):
        return [int(v) for v in (n.get(a) or d).split(',')]
    size, loc, room = two(g, 'Size'), two(g, 'Location'), two(home, 'Size', '64,64')
    r = size[0] / 2 - float(g.get('Thickness') or 0) / 2
    at = (loc[0] + size[0] / 2 + r * math.cos(2 * math.pi * turn), loc[1] + size[1] / 2 + r * math.sin(2 * math.pi * turn))
    return ','.join(str(max(0, min(room[i] - 8, round(at[i] - 4)))) for i in (0, 1))


def add(tree, gauge_page='/HudSpace.ShipReticle.Gauges.SpeedGauge', band=None, tick='inside'):
    page, hud = tree.resolve(gauge_page), tree.resolve('/HudSpace')
    if page is None or hud is None:
        raise SystemExit(f'{gauge_page} or /HudSpace not found in these files')
    data = next((c for c in page.named_children() if c.tag == 'Data' and c.name.lower() == 'codedata'), None)
    parts = {k: tree.resolve(unescape_value(data.get(k)), page) if data is not None and data.get(k) else None
             for k in ('ArcGauge', 'ArcGaugeOverdrive', 'ArcTick', 'Text')}
    if None in parts.values():
        raise SystemExit('CodeData of the gauge must lead to ' + ', '.join(k for k, v in parts.items() if v is None))
    g, home = parts['ArcGauge'], parts['ArcGauge'].parent
    if any(parts[k].parent is not home for k in ('ArcGaugeOverdrive', 'ArcTick')):
        raise SystemExit('gauge, tick and overdrive must stand in the same page')
    clash = [c.name for c in home.named_children() if c.name.lower() in NEW]
    if clash:
        raise SystemExit(f'the page already has {", ".join(clash)}: start from the files without an earlier gauge script')
    size = [int(v) for v in (g.get('Size') or '0,0').split(',')]
    if size[0] != size[1] or size[0] % 2 or size[0] <= 0:
        raise SystemExit(f'the gauge is {size[0]}x{size[1]}: the turned page needs a round ellipse of even size')
    b0, b1 = band or (float(g.get('ArcBegin') or 0), float(g.get('ArcEnd') or 1))
    half = HALF_TICK if tick == 'inside' else 0.0
    begin, end = round(b0 + half, 6), safe_end(round(b1 - half, 6))
    lines, k = script(begin, end, max(b1, end), text='parent.parent.' + _rel(home, parts['Text']) + '.LocalText',
                      gauge=g.name, tick=parts['ArcTick'].name, over=parts['ArcGaugeOverdrive'].name, cap=tick == 'inside')
    f, files = home.file, {id(home.file), id(hud.file)}
    # exact angles: set once by the crosshair, which is shown before the gauge is first calculated. In the file rounded
    # ones, so that the tick is inside the band without the script too
    rounded = math.ceil(begin * 100 - 1e-6) / 100, math.floor(end * 100 + 1e-6) / 100
    f.set_attr(g, 'ArcBegin', f'{rounded[0]:.2f}')
    f.set_attr(g, 'ArcEnd', f'{rounded[1]:.2f}')
    if abs(rounded[0] - begin) + abs(rounded[1] - end) > 1e-6:
        shots = _crosshairs(tree, page)
        if not shots:
            raise SystemExit("no crosshairs found (CodeData key 'Reticles' above the gauge): use --tick centred with angles of two decimals")
        for image in shots:
            to = _rel(image, g)
            old = [t for t in unescape_value(image.get('OnShow') or '').split('\n')
                   if t.strip() and not t.replace(' ', '').lower().startswith((f'{to}.arcbegin='.lower(), f'{to}.arcend='.lower()))]
            image.file.set_attr(image, 'OnShow', '\n'.join(old + [f'{to}.ArcBegin={begin:.6g}', f'{to}.ArcEnd={end:.6g}']))
            files.add(id(image.file))
    same = {a: unescape_value(g.get(a)) for a in ('Location', 'PackLocation', 'PackSize') if g.get(a)}
    fill = _copy_of(g, 'fill', ArcBegin=f'{k["first"]:.2f}', ArcEnd=f'{k["first"] + 0.01:.2f}', Location='0,0', PackLocation=None, PackSize='1,1')
    f.insert_child(home, _page('turn', GetsInput='false', Size=g.get('Size'), Visible='false', inner=[fill], **same), before=g)
    f.insert_child(home, _copy_of(g, 'foot', ArcBegin=f'{b0:.2f}', ArcEnd=f'{k["first"]:.2f}'), before=g)
    if tick == 'inside':            # the overcharge arc ends half a tick before the band does
        over = parts['ArcGaugeOverdrive']
        f.insert_child(home, _copy_of(over, 'cap', ArcBegin=f'{math.floor(end * 100) / 100:.2f}', ArcEnd=f'{b1:.2f}', Visible='false'),
                       before=over)
    mem = [_page(n, GetsInput='false', Size='0,3', Visible='false', **({'MaximumSize': f'{m},16384'} if m else {}))
           for n, m in COUNTERS.items()]
    mem.append("<Ellipse\n\tArcBegin='0.00'\n\tArcEnd='1.00'\n\tGetsInput='false'\n\tInnerRadiusColor='#FFFFFF'\n\tName='reg'\n"
               "\tSize='3,3'\n\tThickness='0.00'\n\tVisible='false'\n/>")
    # last child = drawn first, so its changes show in the same frame. On the band, because a page off screen is not drawn
    f.insert_child(home, _page('script', GetsInput='false', Location=_on_band(home, g, (b0 + b1) / 2), Size='8,8',
                               inner=_pair(lines) + mem))
    flag = f'{_rel(hud, home)}.script.new.SizeX=1'
    old = unescape_value(hud.get('OnShow') or '')
    if flag not in old:
        hud.file.set_attr(hud, 'OnShow', old + ('\n' if old.strip() else '') + flag)
    done = {key: uf for key, uf in tree.files.items() if uf is not None and id(uf) in files}
    return done, {**k, 'begin': begin, 'end': end, 'lines': len(lines)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='*', help='FILE.inc=EDITED.inc: use these versions instead of the ones in --ui')
    ap.add_argument('--ui')
    ap.add_argument('--gauge', default='/HudSpace.ShipReticle.Gauges.SpeedGauge')
    ap.add_argument('--band', nargs=2, type=float, metavar=('BEGIN', 'END'))
    ap.add_argument('--tick', choices=('inside', 'centred'), default='inside')
    ap.add_argument('--print', nargs=3, type=float, metavar=('BEGIN', 'END', 'BAND_END'), dest='show')
    ap.add_argument('-o', '--out')
    a = ap.parse_args()
    if a.show:
        print('\n'.join(REPEAT + script(*a.show)[0]))
        return
    if not a.ui or not a.out:
        ap.error('--ui and -o are needed')
    tree = UITree.load_root(a.ui, overrides=dict(f.split('=', 1) for f in a.files))
    done, info = add(tree, a.gauge, a.band, a.tick)
    os.makedirs(a.out, exist_ok=True)
    for key, uf in done.items():
        uf.save(os.path.join(a.out, key))
        print('wrote', os.path.join(a.out, key))
    print(f"gauge {info['begin']:g} -> {info['end']:g}, script of {info['lines']} lines. The crosshairs' OnShow sets these angles. "
          f"Remove start and end pieces of your own: 'foot' and 'cap' replace them.")


if __name__ == '__main__':
    main()
