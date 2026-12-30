#!/usr/bin/env python3
"""
calibrate.py - fit the UI scale and the reticle point of a SPACE screenshot, and write a scenario for it.

    calibrate.py --ui UI_DIR --tex TEX_DIR SCREENSHOT.png [--base base.scenario.json] \\
                 [-o my.scenario.json] [--overlay check.png]

How: the ship reticle's gauge arcs (speed, weapon capacitor, booster) have a known authored shape.
The tool renders the reticle once at UI scale 1 with the gauges full, keeps the colour families that
form arcs (hue; the reticle cross and the numbers are dropped), and template-matches those masks,
all colours at once, against the same hues in the screenshot over UI scale (coarse at 1/4 resolution,
then 0.005 steps at full resolution) and position. The best match gives the scale and where the
authored reticle point lands = screen_center.
(SwgCuiShipReticle re-centres the reticle page on that point every frame; with the default chase
camera it sits above the screen's middle.)

Accuracy is about 1-2 % in scale and 1-3 px in position when at least one arc covers ~30 degrees
or more. Partially filled gauges are fine. Gauges hidden or recoloured by an edited palette are not:
pass --hue to give the arc hue(s) yourself, e.g. --hue 190 --hue 0.

The output scenario keeps everything else from --base (default: references/default.scenario.json) and
sets screen, scale and screen_center. The overlay shows the screenshot with the fitted circles and the
re-rendered reticle blended on top: check it before trusting the numbers.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(os.path.dirname(HERE), 'references')
DEFAULT_BASE = os.path.join(REF, 'default.scenario.json')


def hsv_arrays(img):
    a = np.asarray(img.convert('RGB')).astype(np.float32) / 255.0
    mx, mn = a.max(2), a.min(2)
    v = mx
    s = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    d = np.maximum(mx - mn, 1e-6)
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60.0
    return h, s, v


def hue_dist(h, c):
    d = np.abs(h - c) % 360
    return np.minimum(d, 360 - d)


def fit_circle_ls(x, y):
    A = np.column_stack([2 * x, 2 * y, np.ones_like(x)])
    b = x * x + y * y
    (cx, cy, c), *_ = np.linalg.lstsq(A, b, rcond=None)
    return cx, cy, float(np.sqrt(max(c + cx * cx + cy * cy, 0)))


def ransac_circle(x, y, band, iters=600, rmin=20, rmax=4000, seed=1):
    n = len(x)
    if n < 30:
        return None
    rng = np.random.default_rng(seed)
    best, best_in = None, None
    for _ in range(iters):
        i = rng.choice(n, 3, replace=False)
        (x1, x2, x3), (y1, y2, y3) = x[i], y[i]
        dd = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
        if abs(dd) < 1e-6:
            continue
        s1, s2, s3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
        cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / dd
        cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / dd
        r = np.hypot(x1 - cx, y1 - cy)
        if not (rmin < r < rmax):
            continue
        inl = np.abs(np.hypot(x - cx, y - cy) - r) < band
        if best_in is None or inl.sum() > best_in.sum():
            best, best_in = (cx, cy, r), inl
    if best is None:
        return None
    for _ in range(3):                                    # refine on inliers
        cx, cy, r = fit_circle_ls(x[best_in], y[best_in])
        best_in = np.abs(np.hypot(x - cx, y - cy) - r) < band
    ang = np.degrees(np.arctan2(y[best_in] - cy, x[best_in] - cx))
    span = _angular_span(ang)
    return dict(cx=float(cx), cy=float(cy), r=float(r), inliers=int(best_in.sum()), span=span)


def _angular_span(ang):
    if len(ang) == 0:
        return 0.0
    a = np.sort(ang % 360)
    gaps = np.diff(np.concatenate([a, a[:1] + 360]))
    return float(360 - gaps.max())


def render_reference(a, base, W, H, scale, center, out, target='/HudSpace.ShipReticle', hide_cross=True):
    sc = dict(base)
    sc.update(screen=[W, H], scale=scale, screen_center=list(center))
    sc['ship'] = dict(base.get('ship', {}), speed=1.0, throttle=1.0, capacitor=1.0, booster=1.0)
    if hide_cross:
        vis = dict(sc.get('visible') or {})
        vis['/HudSpace.ShipReticle.Reticles'] = False  # matched separately as a white shape
        sc['visible'] = vis
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as fh:
        json.dump(sc, fh)
        scp = fh.name
    cmd = [sys.executable, os.path.join(HERE, 'render.py'), '--ui', a.ui, '--tex', a.tex, '--scenario', scp,
           '--target', target, '--bg', '#000000', '--no-placeholders', '-o', out]
    for e in a.edited or []:
        cmd += ['--edited', e]
    r = subprocess.run(cmd, capture_output=True, text=True)
    os.unlink(scp)
    if r.returncode != 0:
        sys.exit('reference render failed:\n' + r.stderr[-2000:])


def arc_families(ref_img, user_hues):
    h, s, v = hsv_arrays(ref_img)
    mask = (s > 0.45) & (v > 0.45)
    if user_hues:
        cands = list(user_hues)
    else:
        hist, edges = np.histogram(h[mask], bins=36, range=(0, 360))
        cands = []
        for i in np.argsort(hist)[::-1]:
            if hist[i] < 200:
                break
            c = (edges[i] + edges[i + 1]) / 2
            if all(hue_dist(np.array([c]), x)[0] > 25 for x in cands):
                cands.append(c)
    fams = []
    for c in cands:
        m = mask & (hue_dist(h, c) < 14)
        ys, xs = np.nonzero(m)
        if len(xs) < 150:
            continue
        # refine the hue centre on these pixels
        hc = float(np.degrees(np.angle(np.exp(1j * np.radians(h[m])).mean()))) % 360
        fams.append(dict(hue=hc, xs=xs.astype(np.float64), ys=ys.astype(np.float64)))
    return fams


def family_masks(img, fams, tol=16, thin=None):
    """Per colour family: saturated, bright pixels of that hue. thin=N removes every region that is
    at least N px wide in both directions (nebulae, planets, explosions); gauge bands and digits are thin."""
    import cv2
    h, s, v = hsv_arrays(img)
    base = (s > 0.4) & (v > 0.4)
    out = []
    for f in fams:
        m = base & (hue_dist(h, f['hue']) < tol)
        if thin:
            m8 = m.astype(np.uint8)
            k = cv2.getStructuringElement(cv2.MORPH_RECT, (thin, thin))
            big = cv2.morphologyEx(m8, cv2.MORPH_OPEN, k)
            big = cv2.dilate(big, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))
            m = m & (big == 0)
        out.append(m)
    return out


def resize_channels(img, size):
    """cv2.resize channel by channel: OpenCV 5 accepts at most 4 channels, and there is one per colour family."""
    import cv2
    return np.dstack([cv2.resize(np.ascontiguousarray(img[..., c]), size, interpolation=cv2.INTER_AREA)
                      for c in range(img.shape[2])])


def match(shot_masks, ref_masks, c0, smin, smax, weights=None):
    """Template-match the reference arc masks (all colour families at once, one channel each) against
    the screenshot masks over scale and position. -> (score, scale, reticle_x, reticle_y)"""
    import cv2
    ys, xs = np.nonzero(np.any(ref_masks, axis=0))
    bx0, by0, bx1, by1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    ref = np.stack([m[by0:by1, bx0:bx1] for m in ref_masks], -1).astype(np.float32)
    shot = np.stack(shot_masks, -1).astype(np.float32)
    H, W = shot.shape[:2]
    weights = weights or [1.0] * ref.shape[2]

    def run(img, q, scales, win=None):
        best = (-1, None, None, None)
        if q > 1:
            small = resize_channels(img, (W // q, H // q))
        else:
            small = img
        small = np.ascontiguousarray(small)
        for sc_ in scales:
            k = sc_ / q
            tw, th = max(4, int(round(ref.shape[1] * k))), max(4, int(round(ref.shape[0] * k)))
            t = np.ascontiguousarray(resize_channels(ref, (tw, th)))
            area = small
            ox = oy = 0
            if win is not None:
                (wx0, wy0, wx1, wy1) = [int(v / q) for v in win]
                wx0, wy0 = max(0, wx0), max(0, wy0)
                wx1, wy1 = min(small.shape[1], wx1 + tw), min(small.shape[0], wy1 + th)
                area = np.ascontiguousarray(small[wy0:wy1, wx0:wx1])
                ox, oy = wx0, wy0
            if area.shape[0] < th or area.shape[1] < tw:
                continue
            acc, wsum = None, 0.0
            for c in range(t.shape[2]):
                tc = np.ascontiguousarray(t[..., c])
                if tc.sum() < 4:
                    continue
                rc = cv2.matchTemplate(np.ascontiguousarray(area[..., c]), tc, cv2.TM_CCORR_NORMED)
                rc = np.nan_to_num(rc)
                wc = weights[c]
                acc = rc * wc if acc is None else acc + rc * wc
                wsum += wc
            if acc is None:
                continue
            r = acc / wsum
            _, mv, _, ml = cv2.minMaxLoc(r)
            if mv > best[0]:
                best = (mv, sc_, (ml[0] + ox) * q, (ml[1] + oy) * q)
        return best

    coarse = run(shot, 4, np.arange(smin, smax + 1e-9, 0.02))
    if coarse[1] is None:
        return None
    _, s0, tx, ty = coarse
    fine = run(shot, 1, np.arange(max(smin, s0 - 0.04), s0 + 0.0401, 0.005),
               win=(tx - 16, ty - 16, tx + 16, ty + 16))
    score, s1, fx, fy = fine if fine[1] is not None else coarse
    rx = fx + (c0[0] - bx0) * s1
    ry = fy + (c0[1] - by0) * s1
    return score, s1, rx, ry


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('screenshot')
    ap.add_argument('--ui', required=True)
    ap.add_argument('--tex', required=True)
    ap.add_argument('--base', default=DEFAULT_BASE, help='scenario to copy everything else from')
    ap.add_argument('--edited', action='append', help='NAME=PATH, as in render.py (if the reticle was edited)')
    ap.add_argument('--hue', type=float, action='append', help='arc hue(s) in degrees, if auto-detection fails')
    ap.add_argument('--scale-range', default='1.0,3.0', help='UI scales to search (min,max)')
    ap.add_argument('--no-cross', action='store_true', help="don't use the reticle cross (e.g. if it is hidden in-game)")
    ap.add_argument('-o', '--out', help='scenario to write (default: <screenshot>.scenario.json)')
    ap.add_argument('--overlay', help='check image (default: <screenshot>.calibration.png)')
    a = ap.parse_args()

    shot = Image.open(a.screenshot).convert('RGB')
    W, H = shot.size
    if W < 1024 or H < 768:
        sys.exit(f'{W}x{H} is smaller than the UI\'s 1024x768 design size: give a full, uncropped, unscaled screenshot')
    base = json.load(open(a.base)) if a.base else {}
    c0 = (W / 2.0, H / 2.0)
    tmp = tempfile.mkdtemp()
    ref_png = os.path.join(tmp, 'ref.png')
    render_reference(a, base, W, H, 1.0, c0, ref_png)
    ref = Image.open(ref_png).convert('RGB')
    fams = arc_families(ref, a.hue)
    arcs = []
    for f in fams:          # gauge arcs and the gauge numbers (the reticle cross is hidden in the reference)
        rfit = ransac_circle(f['xs'], f['ys'], band=6, rmin=10, rmax=min(W, H))
        kind = 'arc' if (rfit is not None and rfit['inliers'] >= 0.5 * len(f['xs']) and rfit['span'] >= 25) else 'text/marks'
        arcs.append(f)
        print(f"colour family hue {f['hue']:3.0f}: {len(f['xs'])} px ({kind}"
              + (f", radius {rfit['r']:.1f} px at scale 1" if kind == 'arc' else '') + ')')
    if not arcs:
        sys.exit('no coloured gauge parts in the reference render (hidden gauges? use --hue)')
    arcs = sorted(arcs, key=lambda f: -len(f['xs']))[:4]
    smin, smax = [float(v) for v in a.scale_range.split(',')]
    thin = int(round(14 * smax)) | 1
    ref_masks = family_masks(ref, arcs)
    shot_masks = family_masks(shot, arcs, thin=thin)
    weights = [1.0] * len(arcs)
    if not a.no_cross:
        # the reticle cross: matched by SHAPE, whatever colour the player gave it (a client option): bright pixels
        # that are not one of the gauge colours
        cross_png = os.path.join(tmp, 'cross.png')
        render_reference(a, base, W, H, 1.0, c0, cross_png, target='/HudSpace.ShipReticle.Reticles', hide_cross=False)
        cr = np.asarray(Image.open(cross_png).convert('L')) > 60
        if cr.sum() > 50:
            import cv2
            hS2, sS2, vS2 = hsv_arrays(shot)
            gauge_hue = np.zeros(hS2.shape, bool)
            for f in arcs:
                gauge_hue |= (sS2 > 0.4) & (hue_dist(hS2, f['hue']) < 16)
            wm = ((vS2 > 0.7) & ~gauge_hue).astype(np.uint8)
            big = cv2.morphologyEx(wm, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (thin, thin)))
            big = cv2.dilate(big, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))
            ref_masks = list(ref_masks) + [cr]
            shot_masks = list(shot_masks) + [(wm > 0) & (big == 0)]
            weights.append(1.5)
            print(f'reticle cross: {int(cr.sum())} px, matched by shape (any colour)')
    m = match(shot_masks, ref_masks, c0, smin, smax, weights)
    if m is None:
        sys.exit('matching failed')
    score, scale, cx, cy = m
    scale_r = round(float(scale), 3)
    conf = 'good' if score > 0.45 else 'LOW - check the overlay' if score > 0.25 else 'VERY LOW - probably wrong'
    print(f'UI scale {scale_r}  reticle point ({cx:.1f}, {cy:.1f})  match {score:.2f} ({conf})')
    sc = dict(base)
    sc.update(screen=[W, H], scale=scale_r, screen_center=[int(round(cx)), int(round(cy))])
    out = a.out or os.path.splitext(a.screenshot)[0] + '.scenario.json'
    json.dump(sc, open(out, 'w'), indent=1)
    print(f'wrote {out}')

    # overlay: screenshot + fitted circles + re-render at the fitted values
    chk_png = os.path.join(tmp, 'chk.png')
    render_reference(a, base, W, H, scale_r, (round(cx), round(cy)), chk_png)
    chk = Image.open(chk_png).convert('RGB')
    ov = Image.blend(shot, chk, 0.5)
    d = ImageDraw.Draw(ov)
    d.line([cx - 12, cy, cx + 12, cy], fill=(255, 255, 0))
    d.line([cx, cy - 12, cx, cy + 12], fill=(255, 255, 0))
    ys_, xs_ = np.nonzero(np.any(np.stack(ref_masks), axis=0))
    pad = int(max(np.hypot(xs_ - c0[0], ys_ - c0[1]).max() * scale_r * 1.3, 60))
    crop = ov.crop((int(cx - pad), int(cy - pad), int(cx + pad), int(cy + pad)))
    op = a.overlay or os.path.splitext(a.screenshot)[0] + '.calibration.png'
    crop.save(op)
    print(f'wrote {op} (yellow = reticle point; the reticle is re-rendered at the fitted values and blended 50/50)')


if __name__ == '__main__':
    main()
