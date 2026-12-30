# Drawing exact shapes, gauges and see-through art without textures

Read this before you build or resize bars, arcs, arrows, borders or filled areas. It builds on format.md section 7
(Ellipse). The formulas come from `UIEllipse::Render` and `CuiArcGuage`; selftest.py compares the main recipes with their
exact polygons. Notes marked *(seen in game)* were measured on a live client and are not proven by the source.

## 1. Rules for every shape
`Rx = Size.x/2 - ThicknessOuter`, `Rxi = Size.x/2 - Thickness`, the same for y. A vertex is `centre + (R cos a, R sin a)`.
- `Thickness <= min(Size.x, Size.y) / 2`. There is one Thickness for both axes, so with `Size.x != Size.y` only the
  shorter axis can reach an inner radius of 0; the inner points then lie on a line through the centre.
- Arcs, `Thickness`, `ThicknessOuter` and `InnerRadiusOpacity` on the 0.01 grid.
- `Location` and `Size` are whole numbers, so centres sit on a 0.5 grid: whole with an even Size, half with an odd one.
  A strip whose centre is half a unit off makes a border that is short on one side and looks like a random gap in game.
- For a circle use **equal** sizes. An odd width with an even height is not round: the radii differ by half a unit. For a centre in
  between, put the circle at (-0.5, -0.5) from the middle of an even-sized page and turn the page: the centre then lies on a
  circle of 0.71 units around the page's middle. `Rotation='0.875'` puts it straight left, `0.125` up, `0.375` right, `0.625` down.
  Arcs turn with the page: subtract the rotation from their angles, and set them by script if they then miss the 0.01 grid.
- Solve sizes in code, then measure the rendered result. Do not judge by eye.
- Edges may or may not be anti-aliased, depending on the player's graphics settings.
  - Two shapes that merely touch can show a hairline of background. Let the lower one run 0.3-0.5 units under the upper
    one, or give both the same vertices (same radius, `CircleSegments` and arc start).
  - A line of N px is N / UI scale units thick. Whole-unit borders come out uneven at fractional scales.
  - **Small rectangles on something that moves look crooked** *(seen in game)* at UI scales like 1.25, 1.5 or 1.75. The element moves in
    whole units, so its edges fall on quarters of a pixel, and an edge exactly on a pixel's middle is drawn or not by rounding, on each
    side differently. Plan the shape in screen pixels from one middle, all edges whole pixels apart, then shift everything by 1/16 px:
    that stays clear of the pixel's middle and of the four sample points of 4x smoothing (1/8, 3/8, 5/8, 7/8). The cure is calculated.

## 2. Recipes
| Shape | How | Watch out for |
|---|---|---|
| **Straight strip**, one quad | Wide ellipse, arc `0.25 - k` → `0.25 + k`, `CircleSegments <= 1/(2k)`. Both long edges are chords, so they are straight | Outer edge at height `Ry cos(2πk)`, half length `Rx sin(2πk)`; the thickness shrinks by `cos(2πk)`; the ends lean by `Thickness sin(2πk)` |
| **Bar that Percent fills** | Two ellipses with the same rect, `Thickness = Size.x/2` exactly, arcs `0.5-k` → `0.5+k` and `k` → `-k`. They share the centre line and fill upward; swap Begin and End of both to fill downward | Needs two CodeData keys driven by the same value (e.g. the radar's `...Left` / `...Right` keys). With one quad the bar is `Size.x cos(2πk)` wide. The ends dent by `Size.x/2 sin(2πk)` in the middle, which shows on wide bars: see section 3. Give both halves the same `InnerRadiusColor` |
| **Right triangle**, legs X and Y | Centre = the right angle, a quarter arc, `CircleSegments='3'`, `Thickness - ThicknessOuter = min(X, Y)`, outer radii X and Y | The brick for every polygon: angles are on the grid and nothing folds. `2X` and `2Y` must be whole numbers whose parity fits the centre |
| **Full triangle** | Two right triangles, centre = middle of the base, arcs `-0.25` → `0` and `0.5` → `0.75` | |
| **Arrowhead with a notch** | Three right triangles per side: above the notch, beside it, and the outer foot. They fit without a gap when the notch is half as high and half as wide as the head | The notch is a real hole, so it also works see-through |
| **Half ellipse on a straight edge** | Centre on the edge, arc of half a turn, `Thickness = min(Size)/2` | Several around a rectangle fill an area with curved sides |
| **Closed border around an arc** | Two thin rings plus one strip per end, the strip in a page rotated to the end angle | Put the strips outside the arc's angle range |
| **Rectangle** | A page with `BackgroundColor` and `BackgroundOpacity` | Whole units only; it is cut at its parent, ellipses are not |

A right triangle with legs 6 (right) and 12 (up), right angle at 56,54:
```
<Ellipse
	ArcBegin='0.75'
	ArcEnd='1.00'
	CircleSegments='3'
	Color='#FFFFFF'
	InnerRadiusColor='#FFFFFF'
	Location='50,42'
	Name='foot'
	ScrollExtent='12,24'
	Size='12,24'
	Thickness='6.00'
/>
```

## 3. Bars with straight ends (OnShow script)
The ends of a quad point along its angles, so they lean less the smaller the angle is. The file cannot go below 0.01 turn (3.6°),
because the HUD copy rounds. **A value set by a script is not rounded**, so a script can use 0.0005 turn on a very tall
ellipse: the ends then lean by 0.18°, and the fill is exactly proportional to Percent. That angles set by a script stay exact was
seen in game on gauges; the bar itself is checked in the preview only, so have the user confirm it.

For each half of the bar recipe above (`Thickness = Size.x/2`), with k = 0.0005 and h = half the bar's height:
- `SizeY = 2 (h / sin(2πk) + (Thickness + ThicknessOuter) / 2)`, whole, even if the centre's y is a whole number and odd if it
  ends in .5
- `LocationY = centre y - SizeY / 2`
- arcs `0.4995` → `0.5005` for one half, `1.0005` → `0.9995` for the other (swap both to fill downward)

Left half of a bar 18 wide and 37 high, centre at 50,50:
```
<Ellipse
	ArcBegin='0.45'
	ArcEnd='0.55'
	CircleSegments='10'
	Color='#FFFFFF'
	InnerRadiusColor='#FFFFFF'
	Location='41,-10'
	Name='left'
	OnShow='ArcBegin=0.4995
ArcEnd=0.5005
SizeY=11786
LocationY=0 - 5843'
	PackLocation='nfn,nfn'
	PackSize='f,f'
	ScrollExtent='18,120'
	Size='18,120'
	Thickness='9.00'
	Visible='false'
/>
```
- **Trigger**: `OnShow` runs when the client shows a hidden widget, so the file needs `Visible='false'`. The radar code shows each
  shield and armour ellipse while its value is above 0, so the script runs exactly when the bar appears. For a crosshair drawn
  by a companion page, add the lines to the `OnShow` of its Image, after `parent.<page>.visible=true`.
- Write the angles as plain numbers. `0.5 - 0.0005` is rounded to 2 decimals like every calculation, a literal is not.
  `LocationY=0 - 5843` is fine (whole number), a bare `-5843` is not (format.md 8e).
- One script can shape other widgets too (`parent.<name>.ArcBegin=...`). Let the fill's script shape its background as well, or
  the two do not match.
- **Keep a usable shape in the file itself.** It is what the player sees if the script does not run.
- Height limit: a widget's `MaximumSize` is 16384 unless the file sets it, so k = 0.0005 reaches a bar 51 units high and 0.001
  one of 102. In general `k >= height / 103000`.
- Lying bars work the same way with `SizeX`, `LocationX` and arcs around 0.25 and 0.75.
- The widget's rectangle now covers the full height of its page, and widgets take mouse input by default. Set
  `GetsInput='false'` if something in that column must stay clickable.

**Any exact rectangle**, also at fractional places, is one strip of the same kind (checked in the preview, not yet confirmed in game).
For a strip from v1 to v2 along its long side:
- m = middle of the long side, rounded to half a unit; long `Size` L = 8000, or 8001 if m ends in .5; long `Location` = m - L / 2
- `R = (L - Thickness - ThicknessOuter) / 2` and `a(v) = asin((v - m) / R) / 2π`

| Strip | ArcBegin | ArcEnd | Drawn at the ellipse's |
|---|---|---|---|
| lying | `0.25 - a(right end)` | `0.25 - a(left end)` | lower edge |
| upright, fills downward | `1 + a(upper end)` | `1 + a(lower end)` | right edge |
| upright, fills upward | `0.5 - a(lower end)` | `0.5 - a(upper end)` | left edge |

- Across: short `Size` 40, its edge on the whole unit just outside the strip. `ThicknessOuter` = distance from that edge to the strip,
  `Thickness` = the same plus the strip's width. Two decimals are enough here.
- `CircleSegments='4'`. Write the angles with 8 decimals, in an `OnShow` that runs in the copy (format.md 8e, "What runs before the
  copy"), and keep a rounded version in the file.

## 4. Arc gauges: ends and ticks (CuiArcGuage)
In turns, with `span = ArcEnd - ArcBegin`:
- **Fill**: `Percent = value + 0.005`, not limited to 1. The fill is always 0.5 % of the span longer than the value and
  runs past the end of the gauge at 100 %.
- **Tick**: 0.015 wide, centred on `ArcBegin + span * value`. At 0 % and 100 % half of it lies outside the gauge.
- **Overdrive** (value above the maximum): the current value becomes the full scale. The fill shrinks to maximum / current, the
  overdrive arc covers the rest from the gauge's end backwards, and the tick moves too. A layout that hides the overdrive arc
  makes an overcharged gauge look partly empty although its number is high.

**Stacking inside a gauge** (first = on top): tick, borders, overdrive, fill, track. Borders on top hide the fill's excess;
with the fill on top it covers the end border. A tick taller than the band goes above the end borders, one that sits
between them goes below.

**A sliver of fill beside the tick, or a gap at the end**, has these causes:
1. The gauge's arc is shorter or longer than the frame drawn around it. Give both the **same angles**.
2. On an ellipse that is not a circle, the edges of a tick are not radial: they point along the parameter angle and lean by
   up to several degrees. One corner reaches the end, the other does not.
3. The tick's ellipse was moved or resized to keep the tick inside a frame. Near 100 % the fill's excess can then overtake it,
   and on a short slanted arc the shifted tick drifts off the band.

What works:
- Put the moving parts of a short slanted arc (gauge, overdrive, tick, track) in a page whose `Rotation` turns the arc's
  middle to 0 turn, with angles on the 0.01 grid, and update the CodeData paths. A span that is a multiple of 0.02 puts the
  middle exactly at 0, so the tick is symmetric. The text must stay outside that page (text does not rotate).
- If the tick needs an ellipse of its own, fit it to conditions, not to a least-squares average: at both ends its outer
  edge passes the gauge's end over the whole band by at least the fill's excess (`0.005 * span * 2π * r`) and by as little as
  possible beyond that; and it covers the band radially at every position, sagitta of the chords included. Search the centre
  on the 0.5 grid with matching Size parity.
- A fill that stops a few percent short of the tick can be real data: the speed gauge's tick is the throttle setting, its
  fill the current speed, and with open wings the ship settles at about 95 % of the throttle *(seen in game)*. Measure angles before
  "fixing" it. The cure is below: "The speed arc stops short of the tick".

**A tick that stays inside the band** *(seen in game)*. The client centres the tick on the value, so shorten the gauge by **half a
tick, 0.0075 turn, at both ends**, and leave the track as it is. The tick then covers exactly the first 0.015 turn of the band at 0 %
and the last 0.015 at 100 %, without a turned page.
- 0.0075 is not on the 0.01 grid, so set it by script, best in the `OnShow` of **every** crosshair Image. It runs before the gauges are
  first calculated: `parent.parent.Gauges.SpeedGauge.arcs.gauge.ArcBegin=0.3675` and the same for `ArcEnd`, with the names of the user's
  file. (The tick's own `OnShow` works as well if it is `Visible='false'` in the file; the tick then uses the new angles from the
  next change of the value on.) In the file shorten by 0.01, so that the tick is inside without the script too.
- The overdrive arc needs nothing: code gives it the gauge's present angles.
- Fill the half tick before the gauge with a fixed ring piece in the fill's colours, below the gauge in drawing order. The tick covers
  it at 0 %. On a gauge whose tick can be elsewhere at 0 (speed 0, throttle up) this stub stays visible; use the track's colours
  there if that bothers.
- The half tick after the gauge only matters when overcharged: a hidden piece in the overdrive's colours, shown and hidden by the
  overdrive arc's `OnShow` / `OnHide`.
- Do not add a piece of fill behind the tick to hide a gap. While the ship accelerates it floats between fill and tick *(seen in game)*.
- The fill now ends under the middle of the tick, so it may be `(0.0075 + 0.005 span) / span` short before a gap shows, with the
  shortened span: 2.6 % for 0.35 turn. That hides a small lag of the speed gauge.
- Keep the tick opaque when the fill is see-through, or the end of the fill shows through it.

**The speed arc stops short of the tick at full throttle.** Players take this for a bug; it is in the stock HUD too *(seen in game)*:
- The gauge's maximum is engine maximum x chassis modifier x engine condition. While the wings are open, the ship's real maximum is
  also multiplied by the chassis' `wing_open_speed_factor` (public source: the client's single-player branch of ShipObject.cpp; online
  the server decides). Measured: 0.94 to 0.951 on fighters with open wings, 1.00 on a gunship. Other chassis can differ.
- **Do not close the gap with a longer fill** (K = 1.047): it sticks out of the band by 5 % on every ship without wings, with closed
  wings, and for gunners *(seen in game)*. No page cuts it off, ellipses are never clipped. It also needs a script that changes the
  gauge's own angles, and that moves the tick while a mouse cursor is on screen (format.md 8e, "It also runs at other moments").
- Do not wait for an overcharge to learn the maximum either: a pilot who has not boosted yet still sees the gap *(seen in game)*.
- What works for every ship and seat: **draw the fill from the speed, not from the client's fill level**.
  `python3 scripts/speedgauge.py --ui UI -o out` adds that to the user's own gauge (`--band 0.36 0.66` = the angles of the visible
  band, `--tick inside|centred`). A fill drawn this way was seen in game. The present version, which stays right with a mouse cursor
  on screen, was flown on a flight model with the client's own script engine and is **not yet confirmed in game**. Tell the user so.

How it works, for changes by hand:
1. `full` is the speed this ship reaches at full throttle in its present state. Whenever speed and throttle are steady it is
   `speed / throttle`. No maximum, no wings and no boost are needed.
2. The fill ends at `ArcBegin + span x speed / full`, never beyond the span: under the tick at a steady speed, and always inside the arc.
3. Steady is judged by the ship's own pace: the number has stood still for more than 3 x (runs between its last two changes) + 5 runs,
   with an unchanged throttle. A fixed count is wrong: at 240 drawings per second a slow ship shows the same number many times in a row
   while it still speeds up. A number that jumps back to the value before lies on the edge between two values: do not start again, but
   wait for the longest time. Wait for it after a throttle change too, until the number has changed **twice**: the first change can come at
   once and says nothing about the pace. (Without this a slow ship was taken for steady on the model, and the fill ran up to 0.1 turn
   ahead for seconds.)
4. The tick reads with two decimals, so a `full` learned at part throttle is up to 0.0025 turn off, one learned at full throttle is
   exact. Keep the old value while it fits the tick within that error.
5. Approach a new value by a quarter of the difference per run, or the fill jumps.
6. The client's own fill, untouched, is the fallback for everything unknown: before the first steady moment, during an overcharge, and
   for crew without a throttle. Code adds 0.5 % to the level, so at full speed it ends at `ArcBegin + 1.005 span`. For crew, who have no
   tick there, turn the gauge by what is missing to the end of the band (`gauge.Rotation=0.006`) instead of changing its angles.
7. Forget `full` on a new flight (`OnShow` of the page `HudSpace` sets a flag, see format.md 8e), when the ship is 15 % faster without an
   overcharge, when an overcharge comes below `full` (engine damaged), and when the speed grows or stays while the tick is at zero
   (somebody else is flying).
- **Full throttle must be readable.** With the tick inside a band that ends on the 0.01 grid, its `ArcBegin` at full throttle is
  exactly between two hundredths (0.6525 - 0.0075 = 0.645). In the client's 32-bit numbers that reads as 0.64, and a test for 0.65 never
  comes true: the fill then stops 0.0025 turn short. End the gauge 0.0001 turn later (0.6526), and it ends under the tick's middle.
  speedgauge.py does this by itself.
- What remains: at part throttle the fill can be up to 0.0045 turn off, which the tick (half width 0.0075) covers. With open wings the
  last 5 % close a fraction of a second after the first steady speed of each flight. After damage or a wing change during an acceleration,
  or when a boost at part throttle ends, the fill is off by that change until the speed is steady again.

**A fill of any length from a script.** Exact numbers can only be written out, and results have two decimals, where 0.01 turn is
about 10 px. So split the length: hundredths in a calculated `ArcEnd`, thousandths by turning the page.
- `turn`: a page over the gauge's rectangle, holding the ellipse `fill` (same sizes, colours and texture as the gauge).
  `fill.ArcEnd = c * 0.01`, and ten lines `d == 3 ? turn.Rotation=0.003`. `Rotation` is in turns, clockwise like the arcs, about `Size / 2`,
  so the page needs an even size and the ellipse must be round.
- `foot`: a still ellipse from the start of the band to the first angle of `fill` plus the same thousandths, so that no gap opens at
  the start. The two pieces meet without overlapping; at most a hairline is visible where they touch.
- `gauge.visible=false` while `turn` is shown. The client goes on writing its fill level and reading its angles, which nobody touches.
- All of this belongs into a small page with the `run` / `flip` pair and the helper pages, last child of the gauge's page (format.md 8e,
  rule 4).

**Rings that fill from both sides to the middle** (shield, armour) *(seen in game)*. A piece has a left and a right ellipse with the same
fill level; each starts at its `ArcBegin`, which stands still, and grows towards its `ArcEnd`:

| Piece | Left half `ArcBegin`, `ArcEnd` | Right half |
|---|---|---|
| front (above) | 0.50, 0.75 | 1.00, 0.75 |
| rear (below) | 0.50, 0.25 | 0.00, 0.25 |

- At 100 % both halves end at the same number and meet without a seam. These quarters need no script and survive the copy.
- Gap between front and rear with level ends: not by angles (the ends would lean, and need more than two decimals) but by shape. Move the
  middle of the front pieces up and of the rear pieces down by d units, and make `Size.y` 2d smaller than `Size.x`. The ring stays as high
  as wide, and the band is equally thick at the sides and in the middle. `Location + Size / 2` must give the middle: `Size.x` even, `Size.y`
  even for a whole d and odd for a d that ends in .5.
- Choose the sizes in screen pixels and divide by the UI scale: middle of the ring on a whole pixel; outer radius, band widths and gaps
  whole pixels. Then left and right, front and rear are mirror images and the outer lines are sharp. When a ring is enlarged by a
  factor, round every one of these numbers so that their sum stays the outer radius. At scale 1.75 the middle can then only stand on
  every 4th unit, so a wanted distance can be missed by up to 3 px; say so.
- A line across the fixed outer ends: one picture per piece, shown by the ellipse's `OnShow` and hidden by its `OnHide`. Let the ellipse
  end a quarter to half a pixel earlier, under that line, and leave a free row beyond line and glow in the picture's box, or they are cut.
- **The moving end cannot have a line of its own**: no script can follow the fill level. Only gauges with an `ArcTick` have one. A plain
  cut looks best with a glow of short reach.

**Gauges and bars with textures** (outline, glow, stripes, lit ends, tick; *seen in game* on arcs and rings, the rest is calculated).
Rules for textures on an Ellipse: format.md 7.
- Order for an arc, from top to bottom: tick, a picture with the dark stripes, pictures of the lit ends, overdrive and its end piece,
  gauge, start piece, a picture of the empty arc (outline, glow, dark background).
- The stripes are one fixed picture above the fill. They stand still while the fill moves and serve the full and the empty part.
- **Stripes that show only in the fill** *(seen in game)*: the same two pictures, but give the stripes the colour of the empty band, and
  make the picture of the empty band thinner under every stripe by exactly what the stripe adds. With band opacity P and stripe
  opacity a, pixel by pixel: `band below = (P - a) / (1 - a)`, which needs a < P. Without a fill both add up to the plain band, over a
  fill the stripes darken it; a sets how strongly. Over a dark fill or overdrive colour such stripes nearly vanish.
- A fill that ends just before the closing line of the empty band (0.7 unit at scale 1.75) keeps that line visible at 100 %, and the arc
  looks closed even without a tick at its end.
- Gauge, overdrive and end pieces only need a texture that changes across the band, e.g. 64 x 8. Make the ring wider than the band by the
  reach of the glow. A lit end (a line across, glow beyond it) belongs in an Image on top, because of the wrap-round at texture edges.
- With `CircleSegments='48'` the tick is a single quad (0.015 turn is less than 1/48), so a square texture is a free drawing of the tick.
  Its middle row is the exact value.
- A see-through overdrive lets the empty arc shine through and changes colour. Make it denser than the fill, e.g. 0.9 over 0.7.
- One upright Ellipse can draw bar and glow together: `Size.x` = twice the strip's width, `Thickness` = half of `Size.x`,
  `ThicknessOuter` 0, angles from section 3 ("fills upward"). The strip runs from the Ellipse's left edge (last texture column) to its
  middle (first column), so the texture is mirrored. The partner for the second CodeData key stays invisible (section 8).
- Code hides a radar bar at 0, so its `OnShow` / `OnHide` can switch a picture of the lit lower end. Draw the line across the upper end
  above the fill: below it a full bar looks open.
- Stripes of 2 dark and 2 light pixels between two 1 px lines come out even at both ends when the bar is 4n px high.
- Lines that stay 1 px wide need at least 2 texture columns per screen pixel, each with the value of the pixel it lies in, and corners on
  whole pixels (format.md 6, "Sharp pictures").

## 5. See-through shapes and gradients
- Set `Opacity` **and** `InnerRadiusOpacity`. The inner one alone changes only the inner edge.
- **Nothing may overlap**: two 50 % pieces give a 75 % spot. Let vertical strips end where horizontal ones begin, and rings end
  where the end strips start. Do not run the fill under a see-through border: use identical radii and the same
  `CircleSegments`, so that both share their vertices.
- An opaque shape on top may keep a full border shape under it: for two borders stack full shapes, the largest at the bottom. Around a
  see-through shape use separate strips with nothing under the fill.
- Neighbouring strokes need the width of all borders between them plus 1-2 px.
- Overlays on something that pulses must be see-through as well: two layers at 55 % give 80 %.
- **Borders must show on every background.** A light border vanishes on white: `#9FEFFF` at 0.9 has a contrast of 1.3 : 1 there. The same hue
  darker, `#4FA9C2` at 0.9, has 2.4 : 1 on white and still 6.4 : 1 on black *(seen in game)*. Check on white, on a bright picture and on
  black.
- A fill of opacity `a` on nothing covers as much as a fill of `(a - b) / (1 - b)` on a background of opacity `b`. Use it to keep a
  fill's look when a background goes under it. Apply it to `Opacity` and `InnerRadiusOpacity`. The match is exact when both have the
  same colour and the background is even; if `a < b` at one edge it cannot be done.
- A faint background that works inside a border is nearly invisible without one. Raise its opacity and say so.

**Gradients** have two ends per ellipse: `InnerRadiusColor` / `InnerRadiusOpacity` at the inner edge, `Color` / `Opacity` at the
outer one, linear in between.
- A bar of two halves has its inner edge in the middle. Give both halves the same middle colour: the average for a gradient
  from side to side, the full colour for "dark at both sides".
- To fade out toward the outside use a small `Opacity` such as `0.02`. `Opacity='0'` hides the whole ellipse, whatever
  `InnerRadiusOpacity` says. Never set `OpacityRelativeMin` on an ellipse with `Opacity` below 1 (format.md 7).
- One band only runs from one edge to the other. "Dark at both edges" on an arc needs an overlay, which also darkens the empty
  part of a gauge.
- A shadow or glow outside a shape consists only of pieces that touch its edge and fade outward: a ring for an arc, thin strips along
  straight edges, quarter discs at the corners. Reach at most half the gap to the neighbour, and put them last in the page, so that
  they lie at the bottom.
- Several triangles do not share a smooth gradient, they show facets. Keep the triangles in one colour and lay **one** see-through
  strip per side over them (quarter arc, `Thickness - ThicknessOuter` = its width) that fades to nothing.

## 6. Areas, and edges under the game's own art
- Two-decimal angles miss diagonals: 0.125 becomes 0.12 or 0.13. Draw quarters at 0, 0.25, 0.5 and 0.75 inside a page with
  `Rotation='0.125'` instead.
- To give a stock picture a dark edge, draw slightly larger shapes on a page below it and show that page from the picture's
  `OnShow` / `OnHide`. Measure the strokes on the rendered picture first: art is often half a unit off centre.
- In a list of presets code only touches the listed Image. An empty Image plus a companion page works, with **both** the
  `OnShow` and the `OnHide` script.

## 7. Copying a shape from a picture the player shows
1. Crop it at 8-10x zoom and measure: outline width and height, inner shape, notch, border width. Divide by the UI scale
   of that picture (calibrate.py, or a gauge of known diameter).
2. Rebuild it from those numbers on the whole-unit / 0.01 grid.
3. Put reference and result side by side at the same zoom **and at several rotations** before building variants.
4. Test directions by numbers: the centre of mass lies on the wanted ray, the halves are mirror images, and the far end is
   narrower than the near end.
Reproduce what the picture shows. Mention a concern about it, but do not redesign it unasked.

## 8. Many layouts from parameters
- Describe a layout by numbers (arc: radius, width, half span, middle angle, circle centre; bar: position, size; text:
  position, alignment) and generate every variant with the same functions. Every check then runs on every variant.
- **Keep the names the CodeData points to**, also when the shape changes, so that files of different variants fit each other.
  A shape that needs one element still needs a partner for the second key: keep an invisible one (`Opacity='0.00'`).
- Height of an arc = `2 R sin(half span)`. "Lower" can mean a shorter arc, a flatter one (larger radius, centre moved to the
  other side) or a squashed ellipse. Ask which, or show the options.
- Turn arcs in a page whose centre is the circle's centre and whose size is even.
- Derive the distance of arrows from the outermost corner of the layout, or they collide with wide layouts.

## 9. Checks for generated files
Run each check on a version with a **known defect** first: a check that misses the old defect proves nothing about the new
file. validate.py already covers whole numbers, decimals, Thickness, empty arcs, missing inner colours and broken bindings.
1. **Preview against a screenshot**: first reproduce the *current* files in the same state as a screenshot, defects included.
   Only then trust previews of new files. When a player reports something the preview does not show, trust the screenshot
   and read the pixel values across the spot; the widths of the steps give the geometry the client used.
2. **Coverage at 100 %**: with everything full, every pixel inside each border is opaque.
3. **Ticks**: about 20 values, not only 0, 50 and 100 % (the worst case is around 99 %), the ends with the fill full,
   empty and overcharged, and the fill 1 to 3 % short of the tick. No fill colour may lie beside or past the tick. Include the states in
   between (accelerating, slowing down, right after a boost) and the ratios measured in the player's screenshots. For a gap below a
   glowing tick compare with a picture of the same tick on an unbroken fill, not with a fixed threshold.
4. **Fill level** at 25, 50 and 75 %, measured along the bar, direction included.
5. **Straightness**: per bar, compare the first and the last covered pixel row over all columns, at several fill levels.
6. **Evenness**: one colour inside each fill and each see-through background. This finds overlaps too small to see. For
   gradients compare the opacity of every pixel across the band with the formula: that finds overlaps, gaps and wrong fades at once.
7. **Mirror**: left and right parts have equal sizes, opposite centres and mirrored angles.
8. **Clearance**: the union of an arrow at 36 or more angles does not touch the readouts with their longest texts.
9. **Nothing else changed**: `uiinc.py diff` against the previous version lists only the paths that were meant to change, and in the
   difference of the old and the new picture everything outside that element is 0.
10. **Colour sweep**: after a global colour change, search the output for the old value, and first check that stock elements
   did not use it as well.
11. **Whole life of scripted pages**: load, pack everything, copy with 2 decimals, then play: random moves, hide and show, another
   resolution, several updates between two drawings. No shape may end up without width. render.py does the first three steps and
   reports a lost shape; `PackModel` in selftest.py is a small model for the rest. **With a mouse cursor too**, at rest over the element,
   over the script's own page and elsewhere: `PackModel.tooltip` packs what the client's tooltip search packs after every drawing. In every
   update the client must find its own values unchanged. A model that runs scripts once per drawing misses this whole class of faults.
12. **Edges on moving elements**: draw them at all quarter-pixel positions, with and without 4 samples per pixel. A smoothed preview
   hides crooked edges.
13. **Textures**: every name in the .inc files has a file, every file is used, and nothing visible lies outside the used `SourceRect`s.
14. **Undoing something**: rebuild from the last good version instead of removing parts by hand, then compare with it.
15. **Start with the state in the player's screenshot**: measure it, reproduce the fault with the old files, then show the same state with
   the new ones.
16. **Who sees it, and in which state**: list for every gauge who can look at it (pilot, gunner, operations) and what the client gives
   each of them (space_hud.md), and preview each. The state nobody tested is the one that breaks.
17. **Scripts that remember something**: a single picture shows only a few drawings. Use the scenario keys `"drawings": 120` and
   `"history": [{"speed": 0.95, "throttle": 1.0}]` (earlier states of the ship), or `--animate`. Then play whole flights on a model, as
   `fly()` in selftest.py does: slow and fast ships, wings open, closed and none, pilot and crew, never boosted and boosted, damage,
   another ship, 30 to 240 drawings per second. Ask of every drawing whether the fill is inside the band and shows either speed / top
   speed or the client's own level, and at a steady speed how far it is from the tick. The old version must fail.
18. **Pieces that fill**: measure the end of the fill at several values on each half, compare left with right, and look for a seam at
   100 %. The same test must find the gap at 98 %.
19. **List every write of every repeating script** and compare it with what the CodeData names. Each write to an element of the client
   needs a reason why code neither reads nor sets that property.
20. **When a test passes but the player sees a fault, the model is wrong.** Go back to the client's source, find the step the model leaves
   out, reproduce the fault, and only then change the file.

## 10. Pitfalls
- An arrowhead close to equilateral (tip around 60°) seems to point the wrong way at some angles. A clear notch at the back
  shows the direction.
- When one ring of a group moves outward, move its label by the same distance *along the radius*, and keep the baselines of a
  text row aligned.
- Wider and longer shapes magnify the lean of the ends. Flat arcs (small k) lean least. Check every size again.
- Borders hide small errors. Check every element again when a style without borders is added. The other way round, a line end
  that looked fine at 50 % can show its lean once the border is nearly solid: check again after raising an opacity.
- A gap between two borders that is thinner than about 1 px flickers while the element moves. Close it or make it 1 px or more.
- Never judge an old picture: render.py and preview_sheet.py delete their output file before they draw, other tools of your own
  should too.
