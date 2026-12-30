---
name: swg-ui-inc
description: Edit Star Wars Galaxies (SWG-Source, SWG Legends and other servers) UI .inc/.ui files safely and preview the result. Use for any change to HUD or window layout files (space HUD, radar, reticles, shield/armor arcs, blips, gauges, ground HUD), for drawing custom bars, arcs, arrows and borders, for UI scripts, for questions about what an element does or where it is drawn, and for before/after images.
---

# SWG UI .inc editing

SWG UI files look like XML but are not (digit-leading and duplicate attributes, `\<` escapes, multi-line
values, mixed CR/LF/CRLF). C++ "mediators" find widgets by name through `CodeData` blocks, and a broken
lookup crashes the client. Never edit them with an XML parser or a formatter: use the scripts here.

Behaviour notes come from the public SWG-Source client. Servers ship modified clients and their own UI files (examples
here often come from the SWG Legends files); where they differ, the user's files and in-game screenshots win.
Nothing here is a style guide: sizes, colours and layouts are the user's choice. Ask for theirs, never reuse another
player's. Keep character names, account names and chat text out of files and pictures meant for sharing.

## Files in this skill
- `scripts/uiinc.py`: lossless parser/editor (library + CLI): tree, find, show, set, del-attr, clone, insert,
  delete, move, diff, roundtrip.
- `scripts/validate.py`: original-vs-edited check: C++ lookups, CodeData, value syntax, order, runtime-overwritten
  properties, clipping, size limits, Ellipse rules, scripts, effector/palette/font references; `--tex` checks textures and
  SourceRect bounds, `--strings` checks @table:key ids.
- `scripts/render.py`: preview renderer ported from the client: layout, palettes, fonts, game-state simulation
  (reticle, gauges, radars, blips, arrows, boxes, missile lock), scripts in the client's order, including the packing before the HUD
  is copied and scripts for every drawn frame, animation (`--animate` → GIF), comparison
  with a screenshot (`--compare`), and `--at X,Y` (what is drawn at a pixel).
- `scripts/preview_sheet.py`: grid of variants x game states; `--highlight` boxes what each variant changes.
- `scripts/index.py`: per-element listing of any file: rect, textures, bindings, runtime behaviour, source line.
- `scripts/calibrate.py`: fits UI scale and reticle point from a full space screenshot; writes a scenario.
- `scripts/palette.py`: list/show palettes, `users ENTRY`, `match` (identify a palette from screenshot colours).
- `scripts/artgen.py`: draws new art (blips, arcs, arrows, brackets, glows...) into a DDS + ImageStyle snippets.
- `scripts/atlas.py`: map of a texture atlas: every SourceRect, who uses it, painted-but-unused shapes.
- `scripts/uiscript.py`: port of the UI script engine: `lint FILE.inc`, `eval 'a = 1 + 2'`.
- `scripts/speedgauge.py`: makes the space HUD's speed arc end under its throttle tick, with wings open or closed (shapes.md 4).
- `scripts/stf.py`: read/write string tables (`.stf`).
- `scripts/selftest.py`: checks all tools on a built-in synthetic UI (`testdata/`), no client files needed. With
  `--ui UI_DIR [--tex TEX_DIR] [--shot SCREENSHOT]` it checks them on a real UI folder; run it after a client/UI update.
- `scripts/extract_contracts.py`, `scripts/extract_ui_schema.py`: rebuild the JSON references from SWG-Source.
- `references/format.md`: **read first**: format, escaping, packing, draw order, clipping, colours, Ellipse
  maths, text and fonts, palettes, effectors, scripts, layout containers, buttons.
- `references/shapes.md`: **read before drawing or resizing bars, arcs, arrows, borders or gauges**: exact shapes without
  textures, gauge ends and ticks, see-through art, copying a shape from a picture, checks for generated files.
- `references/space_hud.md`: each space HUD element: what it is, how it moves/updates, textures, what is
  engine-drawn and cannot be edited.
- `references/default.scenario.json`: generic starting scenario (1920x1080, scale 1, sample ship and contacts).
- `references/*.json`: behaviour notes, runtime-overwritten properties, CodeData contracts, mediator map, schema.

Requirements: python3, Pillow, numpy, cairocffi (needs libcairo2); calibrate.py also needs opencv-python-headless.

## Inputs to get from the user
1. The `.inc` to change and **the whole UI folder** it belongs to (ui_root.ui and every .inc): validation and
   rendering need the full tree. Keep an untouched copy as the original.
2. Textures the element uses (`texture/*.dds` from the client TREs) and, if available, the `font/` folder and
   `string/en/*.stf`. Missing textures render as hatched boxes; say which are missing.
3. Their setup, for previews (next section): resolution, a full uncropped space screenshot, palette.

## Set up the player's scenario
Previews depend on the player's settings; never assume another player's. Copy `references/default.scenario.json`
and adjust it:
- `screen`: their resolution.
- `scale`, `screen_center`: `python3 scripts/calibrate.py --ui UI --tex TEX shot.png -o my.scenario.json`
  (full screenshot with the reticle gauges visible). Trust a "good" score; for "LOW", show the overlay and say so.
- `palette`: ask (Options), or identify it: `palette.py --ui UI match --shot shot.png --sample X,Y,W,H=text1
  --sample X,Y,W,H=contrast1` on texts whose palette entry is known (e.g. the target panel's labels/values).
- `place {path: [x,y,w,h]}` (screen px) for windows the player moved (radar, target panel, counters).
- `set {path: {property: value}}` for colours the client applies at runtime (e.g. the reticle colour option).
Without a screenshot, use the default scenario and say the preview is generic.

## Workflow
1. **Locate.** Read `references/space_hud.md`, then find the element:
   `uiinc.py tree FILE.inc --path radar.pages.radarSpherical --depth 3`, or
   `index.py --ui UI FILE.inc --path /HudSpace.radar --scenario SC -o idx.md`.
   If the user points at a spot on a screenshot: `render.py --ui UI --tex TEX --scenario SC --target /HudSpace
   --at X,Y -o /tmp/x.png` lists what is drawn there, topmost first, with file:line. Nothing listed may mean an
   engine overlay (space_hud.md "Drawn by the engine"). Confirm which element the user means.
2. **Check what code does to it** (index "C++ ... looks up" and "runtime:" lines). Values code sets every frame
   (Percent, tick arcs, texts, visibility, reticle position) cannot be changed in the .inc; change what the code
   reads instead (arc span, thickness, colour, size, texture, children).
3. **Edit with the library**, on a copy:
   ```python
   import sys; sys.path.insert(0, 'SKILL_DIR/scripts')
   from uiinc import UIFile
   f = UIFile.load('ui_hud_space_radar.inc')
   n = f.find('radar.pages.radarSpherical.inner.square.shields.LTshield')   # file-relative, case-insensitive
   f.set_attr(n, 'Thickness', '12.00')
   f.move_node(node, new_parent, before=sibling)   # order = draw order
   f.insert_child(parent, snippet)
   f.save('out/ui_hud_space_radar.inc')
   ```
   Pass values as the client reads them; `set_attr`/`set_text` escape `\ ' < >` (a text colour code `\#FF0000`
   is written as `\\#FF0000`). `Node.get()` returns the text as it stands in the file, so put it through `unescape_value()`
   (also in uiinc) before you change it and set it again. Keep the editor style: `'12.00'` floats, `#RRGGBB`, attributes alphabetical.
   Elements with `PalColor`/`PalText`/`PalBgTint` take the palette's colour: edit the palette entry or the Pal*
   reference instead (format.md 8c). New elements need unique sibling names. Never rename or move anything a
   CodeData path or C++ lookup uses without updating the CodeData value. CLI: `uiinc.py set|clone|insert|move|
   delete|diff` (a clone's children keep their own Locations).
4. **Validate**: `validate.py --ui UI [--tex TEX] [--strings STR] ui_hud_space_radar.inc=out/ui_hud_space_radar.inc`
   must report 0 errors. Explain warnings, especially "overwritten at runtime" and "sticks out of its parent".
   NOTE lines about lookups "already unmet in the original" come from client differences, not from the edit.
5. **Preview and confirm**:
   ```
   python3 scripts/preview_sheet.py --ui UI --tex TEX --scenario SC \
     --variant "Original=" --variant "A: ...=ui_hud_space_radar.inc=out/a.inc" \
     --state 'Full={}' --state 'Damaged={"ship":{"shield_front":0.3,"armor_back":0.4}}' \
     --target /HudSpace.radar --highlight -o sheet.png
   ```
   `--highlight` boxes each variant's changes and reports "NO visible change" when an edit cannot show.
   Offer 2–3 variants when the request is open. `render.py --bg shot.png` overlays a screenshot,
   `--compare shot.png --compare-mode side` puts them side by side, `--animate 3 --fps 15` makes a GIF.
6. **Deliver** the edited file under its original name with the list of changes (path: old → new), the
   validation result, and what the preview could not show.

## Scenario keys (render.py / preview_sheet.py)
`screen [w,h]`, `scale`, `screen_center [x,y]` (reticle point, px; default screen centre), `place {path:[x,y,w,h]}`,
`reticle` (preset index), `radar` (index or page name), `radar_range`, `station` (pilot|operations|gunner|auto),
`position [x,y,z]`,
`ship {speed, speed_max, throttle, capacitor, capacitor_max, booster, booster_max, booster_installed,
shield_front, shield_back, armor_front, armor_back}` (fractions 0..1; >1 = overdrive),
`history [{ship keys, drawings}]` (earlier states, for scripts that remember something), `drawings` (of the last state, default 2),
`contacts [{type: enemy|neutral|ally|player|group|groupleader|asteroid|corpse|faction, pos:[x,y,z] ship-local
(x right, y up, z forward, m), capital, firing, targeted, color}]`,
`damage_arrows [turns]`, `target_arrow turns`, `combat_arrow turns`, `turret_arrows [turns]`,
`arrow_colors {target, combat, turret}`, `lead_indicator [x,y]`, `lead_out_of_range`, `lead_color`,
`waypoints [{screen:[x,y], distance, color}]`, `brackets [{screen:[x,y], radius, kind, selected}]` and
`missile_acquisition {state, radius}` (engine overlays, context only),
`selection_boxes [{screen:[x,y,w,h], kind: hover|group|groupleader|combattarget, color}]`, `missile_lock` (true or {start}),
`palette`, `space_palette` (bool), `strings {"table:key": text}`, `string_dirs [folders]`,
`text_shadow auto|on|off`, `shield_overcharge`, `effectors [{target, effector, start}]`, `run_show_effectors`,
`time`, `ui_clock`, `planar_include_self`, `visible {path: bool}`, `text {path: str}`,
`set {path: {property: value}}`, `background`, `hud_opacity`, `targets [paths]`.

## Recipes
- **Move**: `Location` (UI units = screen px / scale, whole numbers); mind PackLocation and parent clipping.
- **Resize an arc ring**: Ellipse `Size` (+ `ScrollExtent`), keep it centred; ring width = `Thickness`, at most half the
  smaller Size.
- **Any Ellipse in a HUD**: angles, Thickness and InnerRadiusOpacity with at most 2 decimals, always an `InnerRadiusColor`
  (format.md 7).
- **Bars, triangles, arrows, borders, gradients without a texture**: recipes in `shapes.md`; wide bars with straight ends need
  its OnShow script.
- **Speed arc short of the throttle tick, shield and armour rings, stripes in a gauge**: `shapes.md` section 4.
- **Reticle presets**: adding or reordering them changes which one the player's saved number selects; tell them the new number.
- **Radar or blip size, radar guides, target distance elsewhere**: `space_hud.md`.
- **Arc coverage / drain direction**: `ArcBegin`/`ArcEnd` in turns (0 = 3 o'clock, 0.25 = 6, 0.5 = 9,
  0.75 = 12); fill starts at ArcBegin, so swap them to drain the other way.
- **Recolour**: `Color` / `InnerRadiusColor` + `InnerRadiusOpacity`. Images are tinted by ancestors' Color,
  ellipses are not. A `PalColor` means the palette decides (`palette.py users ENTRY` lists everything an entry
  colours; edit it with `uiinc.py set ui_styles.inc Styles.space.palette.<Name> ENTRY '#RRGGBB'`, per palette).
- **Front/back order**: the first child is drawn on top; use `move_node`.
- **Hide**: `Visible='false'` only for elements code does not show at runtime.
- **Remove**: if a CodeData key points at it, leave a hidden stand-in of the same type and name.
- **React to the game** (copy a text, follow a visibility or a moving widget, draw something in its place, scale by code-set size): UI
  scripts, format.md 8e. Read "What runs before the copy" and "It also runs at other moments" there before you write any script. A script
  that repeats never writes a property the client reads: hide the client's element and draw your own.
- **Exact angles in a HUD**: only by a script, and only in an `OnShow` that runs in the copy (format.md 8e).
- **Reticle presets**: chosen by index under ShipReticle.Reticles; append new ones, never reorder.
- **Fonts**: `Font='bold_13'` = face + size; missing sizes snap toward 14 (format.md 8). Colour codes `\#RRGGBB ... \#.`.
- **Text that must fit**: `MaxLines` (1 = single line) + `TruncateElipsis` for '...'.
- **Composite panels**: reorder/hide children to change the stack; Location along the stack axis is ignored.
- **Animations**: edit the effector (Speed, TargetColor, Cycling) or what an On*Effector key points at; window
  open effects are `/Effectors.scale.*` deformers. Preview with `--animate`.
- **Outline vs solid arcs**: `LineSegments='1'` = 1-px outline; remove it for a textured band.
- **Shapes from the atlas**: `atlas.py --ui UI --tex TEX ui_space_hud -o atlas.png` (magenta = unused art).
- **New art**: `artgen.py --demo -o d` shows a spec; `artgen.py spec.json --name ui_mymod_hud -o art/` writes a new
  texture (or `--into TEX/ui_space_hud.dds --ui UI` uses free space of an atlas). Paste from
  `<name>_styles.inc`, validate with `--tex`, and tell the user the .dds goes in the client's `texture/`
  override folder or a TRE. Reversed SourceRects mirror for free. Ellipses need their own `ellipse_profile`
  texture.
- **Engine-drawn things** (ship brackets, target triangles, missile acquisition circles): no .inc controls them;
  say so instead of editing. The thick boxes around group and mission ships are a UI page (space_hud.md, SelectionBoxPage).

## Honesty rules
- CodeData keys or pages the public client does not know (e.g. `autoLevel`, `radar3d`, `MissileLock` in the Legends files):
  their behaviour is in that server's client; say it is unknown.
- The preview is close, not pixel-exact (substitute fonts without the bitmap fonts; Pie, Runner pages, 3D
  viewers and some code-set colours are not simulated; DeformerWave is approximated). Recommend an in-game check. When a
  screenshot and the preview disagree, the screenshot is right.
- Notes marked *(seen in game)* are observations, not source facts. Say so when you rely on one.
- If these references disagree with the user's files, the files win; regenerate listings with index.py.
