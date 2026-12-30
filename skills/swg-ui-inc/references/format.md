# SWG UI script format (.inc / .ui) — how the client reads and draws it

Everything here is taken from the public client source (SWG-Source/client-tools:
`src/external/3rd/library/ui`, `clientUserInterface`, `swgClientUserInterface`).
Servers ship modified clients, so treat runtime details as "stock behaviour, verify in-game".
Examples marked Legends come from the UI files of the SWG Legends server; other servers' files can differ.

## 1. Files and loading
- `ui_root.ui` is the root `Page` (authored 1024x768). It pulls in other files with
  `<include>file.inc</include>`; the included elements become children of the element that holds the `<include>`.
  `ui_hud_space.inc` holds `/HudSpace` and includes `ui_hud_space_ship_reticle.inc`, `ui_hud_space_radar.inc`, etc.
- Files live in the client's TRE archives under `ui/`; textures under `texture/*.dds`; shaders `shader/*.sht`.
- **Not XML.** Attribute names may start with digits (`2.enabled`), contain `+`, or repeat (the loader applies
  them in order, so the last one wins). Values can span lines (OnEnable scripts).
- **Escaping**: the loader drops one backslash before ANY character, in attribute values and in element text.
  So `\'` = quote, `\<` = `<`, and a literal backslash must be written `\\`. Text colour codes therefore
  appear in files as `\\#FF0000` (the client then sees `\#FF0000`). `uiinc.set_attr` / `set_text` take the
  value the client should see and escape it for you. Line endings are mixed (LF, CRLF and bare CR in one file). Never run these files
  through an XML library or a formatter; use `scripts/uiinc.py`, which edits bytes in place.
- The UI editor writes attributes in case-insensitive alphabetical order, one per line, tab-indented.
  Keep that style.
- Comments `<!-- -->` are allowed but rare.

## 2. Names and paths
- `Name` identifies an element. Lookups are **case-insensitive**. Names may contain dots.
- Absolute path: `/HudSpace.radar.pages.radarSpherical` (from the root, dot-separated).
- Relative path (CodeData, Style, effectors): searched from the referring element, then its parent,
  grandparent, and so on (`UIBaseObject::GetObjectFromPath`). At each level the first child (file order)
  whose name matches wins. `this` = the element itself.
- Duplicate sibling names are legal, but path lookups only ever find the FIRST one.

## 3. CodeData: the contract with the C++
A `<Data Name='CodeData' key='relative.path' .../>` inside a page maps lookup names to widgets. A C++ mediator
does `getCodeDataObject(TUIType, var, "key"[, optional])`:
1. It finds `CodeData` by path from its page (walks up parents if the page has none).
2. If the key exists (case-insensitive), the value is resolved as a path from the page.
3. If the key does NOT exist, it falls back to a direct child named exactly like the key.
4. Not found → **FATAL (client crash)** unless the lookup is optional. Wrong widget type → FATAL.
`references/codedata_contracts.json` lists all 2,100+ lookups in the public client; `validate.py` checks them.
CodeData keys that no code reads are harmless; dangling paths are harmless unless some code reads them.

## 4. Layout: Location, Size, packing
- `Location='x,y'` (relative to the parent's top-left), `Size='w,h'`, in UI units. Screen px = units x UI scale.
  The scale depends on the player's resolution and settings: measure it with `scripts/calibrate.py` on a full
  space screenshot.
- `ScrollExtent` ends up as max(Size, MinimumScrollExtent); `MinimumSize`/`MaximumSize` clamp Size.
- Packing re-places a widget when its parent is resized (always, since the root becomes the screen size).
  The relationship is captured from the **authored** geometry against the parent's **authored** size.
  - `PackSize='X,Y'` per axis: `f` fixed; `a` absolute (keeps parentSize - size constant: stretches with
    the parent); `h` half-absolute; `p` proportional (keeps size/parentSize); a number = that fraction of
    the parent (`1,1` = fill the parent).
  - `PackLocation='X,Y'` per axis, three letters: [widget point][f|p][parent point], with n=near (left/top),
    c=centre, f=far (right/bottom). `cfc` = the widget's centre keeps a fixed offset from the parent's centre;
    `fff` = right/bottom edge keeps a fixed distance from the parent's right/bottom; `nfn` = plain
    left/top anchoring; `npn` = proportional position. Aliases like `Left`, `RightFixed`, `Center` exist.
  - No token for an axis = no packing on that axis (the widget keeps its authored Location/Size).
- `Location`, `Size` and the other points are **whole numbers**: a decimal part is cut off, not rounded.
- A page that grows with the screen (`a,a`, `p,p`) stops at its `MaximumSize`, so on a large screen it is that big, not
  the authored `Size`, and its `p,p` children have grown with it. For art that must fit exactly, give the page a fixed
  even size (`Size` = `MinimumSize` = `MaximumSize`), keep its centre, and shift `f,f` children so that their offset
  from the centre stays the same. Children that used to grow (images) then need a larger size of their own.
- Centring (`Center()`, "set location to this centre") divides in whole units, so an odd leftover puts the widget half
  a unit off. Keep widget and parent both even or both odd.
- **Moving something** = change `Location` (and keep its PackLocation semantics in mind: with `cfc` the offset
  from the parent's CENTRE is what is preserved at other resolutions).
- Code can override layout at runtime (ShipReticle is re-centred every frame, radar `square` is forced square,
  arrow templates are `Center()`ed). User-movable windows (radar, chat...) use the player's saved position.
  See `space_hud.md`.

## 5. Drawing order, clipping, colour, opacity
- A page draws ITSELF first, then its children in **reverse file order**: the FIRST child in the file is
  drawn LAST, i.e. ON TOP. To bring something to the front, move it earlier in its parent.
- **Clipping** (UIRenderHelper::RenderWidget, UICanvas::BltFrom, EngineCanvas::RenderQuad):
  - Pictures, text and backgrounds are cut at the rectangle of the widget and of every ancestor. Enlarging an image
    often needs the parent pages enlarged too.
  - **Ellipses are never cut**, textured or not. An ellipse may stick out of its page.
  - Below a widget with a `Rotation`, pictures are not cut either.
  - A widget is skipped, children included, only when its rectangle (taken unrotated) has no common area with the clip
    rectangle. Size alone never hides a widget. This holds for ellipses too: a thin piece drawn just outside a page is
    lost if its whole box lies outside. Choose its centre and `ThicknessOuter` so that the box reaches at least one unit in.
- `Rotation` is in **turns** (0.25 = 90°), clockwise on screen; it rotates the whole subtree. The pivot is `Size/2`
  in whole units, so give rotated pages an **even** size. **Text is not rotated**: its glyphs stay upright, at the place
  they would have without the rotation.
- `Color='#RRGGBB'` multiplies down the tree (child tint x parent tint). **Only 6-digit colours parse**;
  `#AARRGGBB` is rejected (the property is ignored). Use `Opacity` for transparency.
  `PalColor`/`PalText`/`PalBgTint`... name palette entries (palettes live in `ui_styles.inc`) that override
  the colour when set (section 8c).
- Opacity: `effective = (Opacity x parentOpacity) x (1 - OpacityRelativeMin) + OpacityRelativeMin`
  (faded further when below 0.2). OpacityRelativeMin keeps HUD parts readable when the player lowers HUD opacity.
- Background: drawn only if `BackgroundOpacity` > 0 (BackgroundColor alone never sets alpha). With
  `RStyleDefault` pointing at a `RectangleStyle`, the background is a 9-slice: corners at native size, edges
  and centre stretched. (Ship reticles are drawn this way.) Without a style, a page with `BackgroundColor` and
  `BackgroundOpacity` is an exact plain rectangle, the simplest way to fill an area.

## 6. Images and textures
- `SourceResource='texture'` or `'shader:texture'` → `texture/<texture>.dds` drawn with `shader/<shader>.sht`
  (UIManager::GetCanvas splits at ':'; CuiLayer::TextureCanvas binds the texture into the shader's MAIN slot).
  Any UI shader works with any texture, so **new art only needs a new `texture/<name>.dds`** (client override
  folder or TRE). No shader = `shader/uicanvas_filtered.sht`, normal alpha blend; `ui_shader_add` = **additive**
  (glows; black = invisible). Stock HUD textures are uncompressed A8R8G8B8 DDS, 1 mip (`scripts/artgen.py`
  writes the same).
- `SourceRect='left,top,right,bottom'` in texture pixels. **A reversed rect mirrors the image**
  (`511,204,449,322` = horizontally flipped). Default: whole texture.
- `Stretch` (default true) stretches the rect to the widget Size.
- `Style='path'` → an `ImageStyle` (`Source='shader:tex'`, `SourceRect`). With `ImageFrame` children it is
  animated (UIImageStyle::GetFrame): `Playtime` seconds per cycle (default 1), each frame's `Duration` is a
  relative weight; `Loop` (default true) repeats, `Reversing` ping-pongs; with Loop and Reversing false it shows
  frame 1 until Playtime, then the last frame. The clock is the GLOBAL UI clock (ticks since the client
  started), so every image using one style animates in step, whenever it was shown.
- `Offset='x,y'` (units) and `OffsetProportional='x,y'` (% of the drawn size) on an ImageStyle or ImageFrame shift the
  picture inside the widget. Whole numbers; the result is cut toward zero.
- HUD textures are mostly white-on-transparent and get coloured by `Color`.
- **What one Image can show**: two layers, the background (`RStyleDefault`, strength `BackgroundOpacity`) and on top its own
  `Style` / `SourceResource`. Both take `Color`. An ImageFrame can hold several fragments, but each is drawn at the full size of
  the Image, so they cannot build a picture from small pieces. A border around a picture needs a texture or a page of its own.
- With `OpacityRelativeMin='1.00'` the `Opacity` of the widget has no effect down to 0.2; below that it fades to nothing
  (section 5). To weaken a picture drawn by `RStyleDefault`, use `BackgroundOpacity`.
- An `Ellipse` is a kind of `Image` in the client, so code that looks for an Image also accepts an Ellipse.
- **Sharp pictures**: the client shifts every vertex by -0.5 px (`CuiManager::ms_pixelOffset`), so a picture is copied pixel by
  pixel when its corners lie on whole screen pixels and its texture has exactly as many pixels as it covers. (The shift is in the
  source, the result is calculated.)
  - Texture pixels = units x UI scale, and both `page corner in px + Location x scale` and `Size x scale` must be whole. At scale 1.75
    that means steps of 4 units, counted from a unit that falls on a whole pixel.
  - Art made for 2 pixels per unit and shown at 1.75 gives uneven lines, and stripes suffer most.
  - It holds for one UI scale and one place. A page the client moves goes in whole units (1.75 px steps at 1.75); in between, lines
    are a little softer.
- Drawing your own texture:
  - Fully transparent pixels should have the colour of the shape, not black: the filter mixes them in at the edges.
  - Give the file a new name. A file with the name of another texture replaces that texture everywhere.

## 7. Ellipse (all arcs: shields, armor, gauges)
`Ellipse` is an Image subclass drawn as a ring of quads (`UIEllipse::Render`):
- The ellipse fills its widget rect: outer radii = Size/2 - `ThicknessOuter` (default 0), inner radii =
  Size/2 - `Thickness` (default 1). So **Thickness = ring width when ThicknessOuter is 0**.
- **The inner radius does not stop at 0.** The client calls `UIUtils::clamp` but ignores what it returns. With
  `Thickness` over half the Size the inner edge lands on the other side of the centre and the shape folds over itself:
  invisible on an opaque bar, a darker line on a see-through one, a lopsided blob for a filled arc. Keep
  `Thickness <= min(Size.x, Size.y) / 2`; exactly half gives an inner radius of 0 on that axis.
- **In a HUD, an Ellipse's own floats keep 2 decimals.** The HUD on screen is a copy of the page in the file
  (SwgCuiHud::internalCreateFreshHud), and copying writes each property as `%0.2f` text. This rounds `ArcBegin`,
  `ArcEnd`, `Thickness`, `ThicknessOuter` and `InnerRadiusOpacity`. Write them on the 0.01 grid and solve the shape for
  those values; an arc under about 0.01 turn can round to nothing. `Rotation` and `Opacity` are copied exactly, so
  `Rotation='0.125'` is 45° (confirmed in game). Values set later are exact too: by code (Percent, tick and overdrive arcs)
  and **by a script on the element**, which is how to get finer angles (`shapes.md`, "Bars with straight ends").
- **Always write `InnerRadiusColor`.** The same copy turns the unset default into an explicit white inner edge.
- `ArcBegin`/`ArcEnd` are in **turns from 3 o'clock, clockwise on screen**: 0 = right, 0.25 = bottom,
  0.5 = left, 0.75 = top. Negative or >1 values are fine (-0.1 = just above 3 o'clock).
- Percent (set by code, e.g. shield HP): if ArcBegin < ArcEnd the fill grows from ArcBegin toward ArcEnd;
  if ArcBegin > ArcEnd it covers [ArcEnd + span x (1-p), ArcBegin], i.e. it stays **anchored at ArcBegin** and
  shrinks away from ArcEnd. **To choose which end a gauge drains toward, swap ArcBegin/ArcEnd.**
- `CircleSegments` (default 48) = quads per full turn. Short arcs with few segments look faceted. Each edge is a straight
  chord, which can be used on purpose: exact strips, triangles and arrows without a texture are in `shapes.md`.
- Colours: inner edge = `InnerRadiusColor` with alpha `InnerRadiusOpacity` x parent opacity; outer edge = `Color` with
  alpha `Opacity` x parent opacity; linear blend across the ring. For an evenly see-through ring set **both** opacities.
  **These vertex colours ignore parent tints.** The client gets the inner alpha by dividing the drawn opacity by the
  ellipse's own `Opacity`, which has two consequences:
  - `Opacity='0'` hides the whole ellipse, also with an `InnerRadiusOpacity` above 0. For a fade use e.g. `0.02`.
  - `Opacity` below 1 together with `OpacityRelativeMin` above 0 pushes the inner alpha over its one byte, and it wraps round to
    an arbitrary value. Put `OpacityRelativeMin` on the page around the ellipse.
- Texture: `SourceResource` (usually `ui_space_gauge_square`) is stretched **whole onto every segment quad**
  (u across the ring, inner→outer; v along the segment). `SourceRect` is ignored for ellipses.
  - Texture and vertex colours are multiplied. A texture with colours of its own needs `#FFFFFF` for both `Color` and
    `InnerRadiusColor`.
  - With more than one segment every row of the texture must be equal, or the pattern repeats per segment.
  - Whether the texture wraps round at its edges is set in the shader file, which is not public. Assume that it does: if the first
    and the last column (or row) differ, faint dots or a line can show at that edge. Make opposite edges equal, best fully
    transparent.
  - A texture finer than the screen (64 columns over 32 px) makes thin lines change their brightness along an arc. Smooth it by one
    screen pixel first.
- `LineSegments` > 0 switches to **outline (wireframe) mode**: no quads and no texture. It draws 1-screen-pixel
  lines (the width does not grow with UI scale): the inner arc, the outer arc, and radial spokes every
  1/(2·LineSegments) turn from the arc start, plus one at the arc end. `LineSegments='1'` on a short arc gives the
  **hollow-rectangle gauge ticks** (reticle `Gauges.*.arcs.tick`). Engine quirk: the inner arc uses `Color`
  (outer alpha) and the outer arc uses `InnerRadiusColor` (inner alpha); spokes blend Color → InnerRadiusColor going
  outward. To make a solid tick, remove `LineSegments` (the quads then show the stretched texture).

## 8. Text, fonts and string ids
- `Text` widgets: `Font`, `TextColor`, `TextAlignment` (Left/Center/Right), `TextAlignmentVertical`,
  `DropShadowDepth`, `LocalText` (or element content, or `@table:key` ids). Most HUD texts are overwritten by
  code every frame; their authored text is a sample.
- Inline codes inside text (as the client sees them): `\#RRGGBB` switch colour, `\#.` back to the default,
  `\#p<entry> ` a palette colour (ends at a space); `\>NN`, `\^NN`, `\%NN`, `\@NN` indent/position. `\n` = new line.
- `Font='bold_13'` is a LOGICAL font: face `bold` → `FontFaces_en_bold` in ui_textstylemanager.inc
  (`verdana_bold`), size 13 → `/Fonts.verdana_bold_13` = `ui/font/verdana_bold_13.inc`, a bitmap font
  (`TextStyle` with `Leading` + one `FontCharacter` per glyph: Code, SourceFile texture, SourceRect, Advance,
  AdvancePre). Font files are NOT included from ui_root.ui: UITextStyleManager loads every file listed in
  `Fonts_en` into a `/Fonts` namespace at start-up (render.py reads `<UI_DIR>/font/*.inc` the same way).
  Faces in the Legends files: default=verdana, bold=verdana_bold, fixed=lucida_console, aurabesh.
  Sizes: verdana 12,13,14,16,17,18,20,22; verdana_bold 12,13,14,16,17,18,20,22,24; lucida 12,14; aurabesh 12,18,24.
  **A missing size is replaced by the nearest existing one, searching toward 14** (bold_15 → bold_14,
  bold_11 → bold_12); an unknown face falls back to `default`.
- A `Font` that starts with `/` is a path to a `TextStyle`, and its name must end in `_<size>`:
  `Font='/Styles.myDigits_13'`. Put the style outside the HUD page (e.g. in ui_styles.inc): while the HUD is copied its page
  has another name, and a path into it does not resolve. Glyphs the style lacks are skipped with zero width.
- Drop shadows: UIText `DropShadow` (default true) AND (`DropShadowAutoDetect='false'` OR the font's
  `DropShadowsEnabled`); offset 1,1, black.
- String ids: CuiLayer::StringFactory splits the text at spaces and replaces EVERY token that starts with `@`:
  `@table:key` → string/<locale>/<table>.stf entry `key` (table may contain `/`); `@key` alone uses table `ui`.
  Other tokens are kept, so `Text='@ui_spacehud:shield 100%'` works. A missing id shows raw.
  `.stf` format (LocalizedStringTable): int32 magic 0xABCD, uint8 version (0/1), uint32 next id, uint32 count,
  entries (id, [v1: source CRC], length, UTF-16LE text), then names (id, length, ASCII key).
  `scripts/stf.py` dumps, reads and writes them; render.py `--strings <client>/string/en` uses the real text.
- Word wrap (UITextStyle::GetWrappedTextInfo): greedy; when the next glyph would pass the width (Size minus
  `TextMargins`) the line breaks after the last ' ', '-', ',' or ';' on it (or mid-word if there is none).
  `MaxLines` (default -1 = unlimited; 1 = never wrap) stops wrapping, and with `TruncateElipsis` (default true)
  the last line is cut to fit with '...'. Glyphs with no FontCharacter are skipped (zero width). The space a line
  breaks at does not count for its width, so centred lines are centred on their visible text.

## 8c. Palettes (PalColor & co.)
- The root page's `palette` property names a `Palette` object. In space the client uses
  `/Styles.space.palette.<name>` (player's Options choice; a palette without `SpaceEnabled='true'` falls back to
  Alpha_Blue), on the ground `/Styles.palette.<name>`. `palette.py list` shows them.
  The Legends ui_styles.inc has 15 of each: Protean,
  Force_Lightning, Force_Consular, Force_Grey_Jedi, Force_Jedi, Force_Sith, C3PO, Imperial, Tintolive, Destroyer,
  Rebel_Flight_Suits, Rebel, Windu_Purple, Hutt, Alpha_Blue.
- A palette is a list of `entry='#RRGGBB'` or `entry='otherEntry'` (references resolve recursively).
- Widgets carry palette properties that, when the entry exists, OVERWRITE the real colour property on every
  palette change: `PalColor`→Color, `PalBgColor`→BackgroundColor, `PalBgTint`→BackgroundTint,
  `PalText`→TextColor (Text, Checkbox), `PalPie`→PieColor, RectangleStyle `PalColor`→Color, ButtonStyle
  `PalNormalIcon/PalNormalText/PalHoverIcon/PalHoverText/PalActivatedIcon/PalActivatedText/PalSelectedIcon/
  PalSelectedText/PalDisabledIcon/PalDisabledText` → the matching state colours, ColorEffector
  `PalTarget/PalTarget2` → TargetColor/TargetColor2.
- Identify a player's palette from a screenshot with `scripts/palette.py match` (sample texts whose entry you
  know); see who an entry colours with `palette.py users ENTRY`.
- **Consequence: on an element with `PalColor`, editing `Color` does nothing.** Either change the entry in the
  palette(s) (affects everything using it, in every palette you edit), point `PalColor` at another entry, or
  remove `PalColor` so `Color` is used. `PalShade` (float) multiplies the widget colour.

## 8d. Effectors (animation)
- Defined mostly in `ui_effectors.inc` (`/Effectors...`). Started by widget properties `OnShowEffector`,
  `OnHideEffector`, `OnEnableEffector`, `OnDisableEffector`, `OnHoverInEffector`, `OnHoverOutEffector`,
  `OnActivateEffector`, `OnDeactivateEffector`, by Runner pages (`RunEffectorsOn/Off`) or by C++ (CodeData).
- The UI ticks effectors at most 60 times per second:
  - `ColorEffector`: each RGB channel moves `int(255 x Speed / 60)` per tick toward `TargetColor` (≈ 1/Speed
    seconds for a full swing); `Cycling='true'` ping-pongs to `TargetColor2`. Flags pick the property:
    `Background` (BackgroundColor), `BackgroundTint`, `Icon` (button IconColor), else Color; `ForceColor`.
  - `OpacityEffector`: opacity moves `Speed/60` per tick toward `TargetOpacity` (`Cycling` → `TargetOpacity2`);
    `Background` targets BackgroundOpacity. FadeFull = Speed 2 (0.5 s), slow fadeout = Speed 1 (1 s).
  - `RotationEffector`: one full turn every `Period` seconds (`Cycling`) or stops at `Target`.
  - `LocationEffector` / `SizeEffector`: move toward TargetLocation/TargetSize at `Speed='x,y'` **pixels per
    second** per axis (accumulated per tick, whole pixels).
  - Deformers move the VERTICES the widget and its children draw (after clipping, so the clip rect does not
    move). Run like effectors (`OnShowEffector='/Effectors.scale.scaleMiddleOut'`, or by C++):
    - `DeformerRotate` (Legends files: `/Effectors.scale.*`, window open animations): `DurationInSeconds` (0.5),
      `StartDelayInSeconds` (0). Focus = the centre (`FromTheCenter`, default true) or the corner picked by
      `HorizontalRight`/`VerticalDown`. `SlideIn='true'`: every point slides from the focus to its place with
      smoothstep timing (= the window grows out of the focus; `HorizontalActive`/`VerticalActive` choose axes).
      Otherwise it spins about the focus from `RotateStartDegrees` to `RotateStopDegrees` (0→360).
      `RotateStopThenHold` (true). **Its clock runs at 1.8x real time** (it adds ticks x 0.03 with 60 ticks/s),
      so `DurationInSeconds='0.4'` lasts about 0.22 s on screen.
    - `DeformerWave`: offset = sin(rate·π·phase)·strength per axis, in screen pixels (`WaveFrequency`,
      `WaveStrength` as x,y). Phase = time·position (default: looks like a jitter/shake) or time+position with
      `WaveInterpolate`; `WaveSingleShot` fades rate/strength to `WaveFrequencyEnd`/`WaveStrengthEnd` over
      `WaveDuration` (3 s) then stops. Space: `missileLockOnYouDeformer` (strength 3,1; frequency 7,3) shakes
      the missile warning for 3 s.
  - render.py `--animate` simulates all of these (DeformerWave approximated per widget, not per vertex).
- A saved `UIColorEffectorCycle='1'` attribute on a widget is editor-leaked runtime state: a cycling effector
  then heads to TargetColor2 first. Harmless; leave it.

## 8e. Scripts (OnShow, OnHide, OnSizeChanged, ...)
Port of the engine with a linter: `scripts/uiscript.py` (`lint FILE.inc`, `eval 'a = 1 + 2'`). validate.py lints changed
scripts, render.py runs OnShow / OnHide / OnSizeChanged.

**Events**: `OnShow`, `OnHide`, `OnEnable`, `OnDisable`, `OnActivate`, `OnDeactivate`, `OnHoverIn`, `OnHoverOut`,
`OnSizeChanged`, `OnRunScript` on every widget; `OnPress` (buttons), `OnSet` / `OnUnset` (checkboxes), `OnSelect`
(lists, dropdowns), `OnChange` / `OnOverflow` (Textbox). The show/hide, enable, activate and size events run only when
the value really changes. A `Text` has **no** "text changed" event.

**Statements**: one per line, `#` starts a comment, **inside quotes too**. So a script cannot contain a colour: `Color='#FF0000'`
leaves a quotation open and the client drops the whole script. Copy the colour from a property of another widget.
- `path=value` sets a property; the right side can be a path too: `parent.copy.LocalText=parent.source.LocalText`.
  `child.prop` goes to a DIRECT child (one level per dot), `parent.` goes up. `pack=t` calls Pack().
- Single-axis properties: `SizeX`, `SizeY`, `LocationX`, `LocationY`, `MinimumSizeX`, ...
- `cond ? statement` runs one statement. Conditions: `==` and `!=` (text, ignoring case), `<`, `>`, `&&`, `||`, `!`.
- A comparison can be assigned: `box.visible=parent.SizeX > 79 && parent.SizeY > 79`.
- Arithmetic: `+ - * /` and `^` (= the larger of two). Results are rounded to 2 decimals, and a size cuts them to a whole
  number. A number you write out is passed on unchanged: `ArcBegin=0.4995` works, `ArcBegin=0.5 - 0.0005` gives 0.50.
- Reading an Ellipse's `ArcBegin`, `ArcEnd`, `Thickness`, `ThicknessOuter` or `InnerRadiusOpacity` gives 2 decimals. Its fill level
  (Percent) is no property at all: a script can neither read nor set it.
- The client calculates with 32-bit floats: `0.37 / 2` gives 0.19. uiscript.py does the same.
- **Memory of a script** = the `SizeX` of hidden pages, whole numbers: `parent.count.SizeX=parent.count.SizeX - 1`. The lower limit 0
  comes by itself (`parent.count.SizeX ^ 3` sets a higher one), an upper limit from `MaximumSize='46,16384'`. Without it 16384 is the
  largest size. For larger numbers or decimals use a float property, such as the `Thickness` of a hidden Ellipse (two decimals).
- Do not divide before comparing, the result loses its decimals: `a * 579 < b * c` instead of `a / c < b / 579`. A division by zero
  gives 0. An empty source text gives the size 0 and does not stop the script.
- **Readable in a gauge page** (CuiArcGuage): the number (`text.LocalText`, whole; for the speed gauge speed x 10), the tick
  (`tick.ArcBegin` and `tick.ArcEnd`, two decimals each), and whether there is an overcharge (`overdrive.visible`). Not readable: fill
  level and maximum. The mean of the tick's two ends gives its middle to +-0.0025 turn, twice as exact as one of them.
- The client recalculates a gauge only when one of its values changed, and takes the angles the gauge has at that moment. So a wrong
  angle can show many frames later, and only now and then.

**Traps** (nothing is reported in game):
- `/` is the division operator. An absolute path or `../` must be quoted (`'../x.visible'=true`, in the file `\'../x.visible\'`),
  or use a `parent.` chain.
- A negative number must be quoted (`x='-3'`) or written as `x=0 - 3`. For angles around 0 write one turn more (`1.0005`, `0.9995`).
  `<`, `>` and `^` need spaces around them; `<=` and `>=` only work quoted.
- Everything after a closing `)` is dropped. Avoid parentheses.
- Operators of equal rank group from the right: `a - b - c` is `a - (b - c)`. Use one operator per statement.
- If the target path does not match, the assignment is stored as a custom property and nothing happens.
- If a **source** path does not match, the path text itself is assigned. Keep such a text hidden until a later line shows it.
- A script already running on a widget is not started again on it. Still write size scripts so that a second run changes
  nothing.
- `OnShow` runs only when the widget goes from hidden to visible. If code shows it, the file needs `Visible='false'`.
- Indentation in front of a script line is harmless, but in other multi-line values (tooltips, texts) it becomes part of the
  value. `uiinc.py insert` leaves such lines as written.

**What runs before the copy.** The player never sees the page from the file, but a copy of it:
1. The client packs **every** page of the loaded files, hidden ones too (`ForcePackChildren`): at start, at every change of the
   resolution, and once more right before the copy (SwgCuiHud::internalCreateFreshHud). Packing runs `OnSizeChanged`, and through it
   the `OnShow` of everything such a script shows.
2. The copy takes over the result: sizes, places, `Visible`, and an Ellipse's floats with 2 decimals.
3. Only then does code show its widgets, and their `OnShow` runs in the copy.

So **exact numbers must be set in the copy**. Set too early, 0.24983 and 0.25015 both become 0.25: the shape has no width, and its
`OnShow` does not run again, because `Visible` was copied too *(seen in game)*.

| Script | Runs before the copy? | For exact angles? |
|---|---|---|
| `OnShow` of a widget that only code shows (crosshair Image, shield or armour ellipse, lead marker) | no | yes |
| `OnShow` of a page that such a script shows | no | yes |
| `OnSizeChanged`, and everything it shows | **yes**, through packing | only if it sets the numbers again on every run |

Rule: from "code shows X" to "the numbers are set" use only `OnShow`, and let no step depend on packing. render.py goes through the
same steps, so a shape that is lost in game is missing in the preview too, with a note.
- The chosen crosshair is shown while the reticle is being created, before the gauges are first calculated, and again when the
  player picks another one. Its `OnShow` is therefore a good place for exact numbers anywhere in the reticle. Put the same lines
  into **every** crosshair Image.

**A script for every drawn frame** *(seen in game)*: two small pages in the page that is drawn.
```
<Page
	GetsInput='false'
	Name='run'
	OnSizeChanged='SizeX=3
parent.flip.visible=true
parent.flip.visible=false
(your lines)'
	PackSize='1,f'
	Size='3,3'
/>
<Page
	GetsInput='false'
	Name='flip'
	Size='3,3'
	Visible='false'
/>
```
- Why it repeats: `PackSize` `1` makes `run` as wide as its parent whenever the parent packs, the script makes it 3 wide again, and
  changing the visibility of a child marks the parent for packing. A page packs first and then draws its children, the first
  child in the file last. So every drawing packs, resizes and runs the script, after the client's own changes of that frame.
- It runs only while the parent is drawn. `run.SizeX=2` starts it by hand.
- Do not write `parent.pack=t` instead of the two `flip` lines. Started from outside a packing it packs at once, while the script still
  counts as running, and the chain stops.
- Set `GetsInput='false'` on the **parent** too, so that the pages take no clicks and the client's searches for input skip them.
- Keep the order: size and flip first, so that the chain goes on even if a later path is wrong.

**It also runs at other moments.** While a mouse cursor is on screen (in space: the free mouse mode), the client looks for a tooltip
after every drawing, once the cursor has rested for about 0.66 s, or at once over an element with `TooltipDelay='false'`
(UIManager::Render). This search ignores `GetsInput`. It enters the visible pages under the cursor and packs each one that is marked for
packing, and a page with a `run` / `flip` pair always is. So the script runs a second time, after everything was drawn, and the client's
next update finds what that run left behind. In game a script changed `gauge.ArcEnd` for the drawing and the page drawn last restored it:
with the cursor on screen the wrong angle stayed, and the tick, which code works out from these angles, jumped up and down without end
*(seen in game; on the model in selftest.py it happens whenever the cursor is over the element but not over the restoring page)*.
Rules for every script that runs again and again:
1. **Never write a property that the client reads or sets itself**, not even for the length of one drawing. For a CuiArcGuage these are
   `ArcBegin` and `ArcEnd` of the gauge (read), angles and `Visible` of tick and overdrive, and the text (set). Safe on the client's
   elements is what code neither reads nor sets there: `Visible` and `Rotation` of the gauge, `BackgroundOpacity` of a lead marker.
   Setting a value once that it then keeps, such as exact angles in a crosshair's `OnShow`, is fine. validate.py warns about gauges.
2. To show something else than the client's value, hide the client's element and draw your own beside it.
3. One run more or less, at any moment, must not change the picture. Copying the client's present state is safe. Counting drawings is
   only safe if twice as many runs do no harm.
4. Put `run`, `flip` and all helper pages into a **small page of their own** (8 x 8) instead of the element's big page: then the cursor
   finds them on that one spot only, and the big page is not packed in every frame. That page must be the **last** child of the element's
   page, so that it is drawn first and its changes show in the same frame. Place it beside or on the visible shapes: a page that lies
   completely off screen is not drawn, and its script never runs.

Other triggers: a widget that code hides and shows on every update. In the space HUD that is the radar's station icon
(SwgCuiSpaceRadar::setStationIcon), so its `OnShow` runs every frame while the radar is open. A widget code only ever *shows* also
works if its script ends with `visible=false`: the optional CuiArcGuage key `ArcOverlay` (an Ellipse) is a harmless host that fires
whenever the gauge changes.

**A page that follows a widget the client moves** *(seen in game)*. Moving a widget starts no script and does not make its parent pack,
so copy the position once per drawn frame. `mark` stands for the moved widget; `follow` is its sibling:
```
<Page
	AbsorbsInput='false'
	GetsInput='false'
	Name='follow'
	PackSize='1,1'
	Size='1024,768'
	Visible='false'
>
	<Page
		Name='run'
		OnSizeChanged='SizeX=3
parent.flip.visible=true
parent.flip.visible=false
parent.copy.LocationX=parent.parent.mark.LocationX
parent.copy.LocationY=parent.parent.mark.LocationY
parent.copy.visible=true'
		PackSize='1,f'
		Size='3,3'
	/>
	<Page
		Name='flip'
		Size='3,3'
		Visible='false'
	/>
	<Page
		Name='copy'
		Size='46,44'
		Visible='false'
	>
		(the shapes to draw)
	</Page>
</Page>
```
- On the moved widget: `OnShow='parent.follow.visible=true` + new line + `parent.follow.run.SizeX=2'` and
  `OnHide='parent.follow.visible=false'`. While it is hidden nothing runs. It must go from hidden to visible once, so it needs
  `Visible='false'` in the file unless code hides it at start-up (the lead markers are hidden by code).
- `Location` of `follow` is 0,0 and `Size` that of its parent, so both widgets use the same coordinates. Give `copy` the size of the
  moved widget, or a margin M around it: `parent.copy.LocationX=parent.parent.mark.LocationX - M`, the same for Y.
  `GetsInput='false'` matters because the page covers its whole parent and would take the mouse. The script may still run between two
  drawings; that is harmless here, because it only copies.
- **Exact angles for shapes in `copy` belong in the `OnShow` of `follow`** (`copy.bar.ArcBegin=0.24983`), not in that of `copy`: `run`
  shows `copy` already before the HUD is copied. (The failure was seen in game, the cure is tested on the preview and on the model
  in selftest.py.)
- Extras only: leave the real widget visible. If a client behaves differently, only the extra is wrong.
- **In place of the widget**: for a picture drawn by `RStyleDefault` add `parent.parent.mark.BackgroundOpacity=0` as the last line of
  `run`. The widget stays "visible" for the client, so its `OnShow` and `OnHide` still work.
- Two widgets that take turns need a `follow` page each (space_hud.md, lead marker).

**To show something else than the client's value**, hide the client's element and draw your own beside it (rule 2 above). Do not change the
value for the drawing and let a page that is drawn last restore it: that looks right without a cursor and fails with one *(seen in game)*.
A complete example is `speedgauge.py` (shapes.md 4).

**What a script has collected survives landing and launching.** The client keeps its copy of the space HUD for the same character and
builds a new one only for another account, server or character (SwgCuiHudFactory). So a script must be told about a new flight: the
`OnShow` of the page `HudSpace` runs whenever the HUD is switched on, e.g. `OnShow='ShipReticle.Gauges.SpeedGauge.arcs.script.new.SizeX=1'`. It also
runs when the player hides and shows the interface, so treat it as "perhaps new" and check with the next value that changes.
(`ShipReticle` itself is not hidden between flights, only while docking or by the player's options.)

## 8f. Composite and VolumePage (automatic layout)
- `Composite` re-positions its VISIBLE children every pack, in file order: `Orientation` Vertical (default) /
  Horizontal; `SpacingType` Spread (default: stack, then distribute leftover space per `Padding`), Constant
  (stack with `Spacing` between), Fill (split the length equally; FillRemainder gives the rest to the last),
  Skinned; `Padding` Internal (default) / External / Both; `Alignment` Front / Center / Back (Constant & Fill).
  Horizontal Constant composites size Text children to their text width. Child Location along the stacking
  axis is ignored - change the ORDER (or Visible) instead. Hiding a child closes the gap (scripts use
  `parent.pack=t` on show/hide for that).
- `VolumePage` lays children out in a grid: `CellSize` (32,32), `CellPadding` (2,2), `CellCountFixed`
  (fixed columns/rows), row-major, wrapping at the page width. Toolbars and icon grids use it.

## 8g. Buttons
- `Style` → `ButtonStyle` (per-state icon/text colours, `NormalTextStyle` font, `NormalTextMargin`,
  `RStyleDefault` background). The background is drawn only if the BUTTON has `BackgroundOpacity` > 0.
- `Icon` → ImageStyle drawn at its NATIVE size (`IconShrink`/`IconStretch` allow scaling to the available area,
  `IconMinSize`/`IconMaxSize` clamp), vertically centred inside `IconMargin`, `IconAlignment` Left (default) /
  Center / Right. Icon colour = parent tint x `IconColor` x style NormalIconColor (palette PalNormalIcon).
- `RenderIconBehind='true'` draws icon and text under the background.

## 9. Other element types you will meet
`Page`, `Composite` (auto-arranges its children, section 8f), `Button` (Style + Icon),
`Image`, `Ellipse`, `Text`, `Pie`, `Runner` (animated sequence container: RunLoops, RunSpacing, RunAdvance, RunEffectorsOn/Off; not simulated),
`TabbedPane`, `Scrollbar`, `Textbox`, `CuiWidget3dObjectListViewer` (3D object view), `Data`/`DataSource`,
`Namespace` (non-visual grouping, used for styles),
`ImageStyle`, `RectangleStyle`, `ColorEffector`/`OpacityEffector`/`LocationEffector` (animations run by code or
by `OnEnableEffector`...), `DeformerWave`/`DeformerRotate` (8d). `references/ui_schema.json` lists every type
and its properties.
- `Pie` (ground only: toolbar cooldown sweeps, not in the space HUD): a filled wedge/ring drawn from
  `PieAngleStart` over `PieValue` (0..1) of a turn, `PieInnerRadiusType`/`SquaredOff` for ring and square
  shapes, `PieColor`/`PalPie`, `PieOpacity`. render.py does not draw it (it shows nothing).

## 9b. HUD opacity option
The Options HUD opacity slider (0.1–1.0) is applied to workspace windows through updateOpacities; elements with
`OpacityRelativeMin` stay more visible (see section 5).

## 10. Runtime-only effects the files do not show
Template ("sample...") pages hidden and duplicated by code; effectors (blinking, colour cycles); values set every
frame (Percent, Text, Rotation, Visible); user-saved window positions/sizes; Options-driven choices (reticle
preset, radar style, target arrow, damager arrow); palette choice; changes in a server's own client.
