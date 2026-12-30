# Space HUD element guide (public-client behaviour)

Format per element: **name** | path | file — what it is on screen; how it moves/updates; files it uses.
Sizes and positions are in UI units unless marked px; on screen they depend on the player's resolution, UI
scale and saved window positions (see SKILL.md "Set up the player's scenario"). Names, sizes and colours are those of the
SWG Legends UI files, taken as the example; other servers' files can differ, and the user's own files win. *(seen in game)*
marks what was observed on a live client and is not in the public source. For a full per-element listing
(every child, rect, texture, binding, source line) run `scripts/index.py` on the user's files.

Root: `/HudSpace` (ui_hud_space.inc), `PackSize 1,1` = whole screen. Its CodeData hands sub-pages to mediators:
`radarpage → radar`, `ShipReticle → ShipReticle`, `AllTargets → AllTargets`, `flyout → FlyAway`,
`targetspage → SpaceTarget`, `missileCount`, `SystemMessage`, `toolbar`, `chatwindow`, `ButtonBar`, `incap`...
The base `ui_space_hud` texture (512x512 atlas, white shapes) is used by most icons, brackets and glows.

## ui_hud_space_ship_reticle.inc — space, ship (main reticle + arc gauges)

- **ShipReticle** | /HudSpace.ShipReticle — container 354x284. Mediator SwgCuiShipReticle **re-centres it on
  the "screen centre" every frame**, which SwgCuiAllTargetsSpace sets to the projection of the aim point:
  muzzle position + aim direction x distance, the distance easing (about 1 s) toward your target's lead
  distance, or toward the weapons' range (minimum 128 m) when there is no target in range; never closer than
  32 m + your ship's radius. With the chase camera above and behind the ship that point lands above the middle
  of the screen (calibrate.py measures it), and it drifts as targets come and go. It is clamped to the screen
  minus half the dead-zone, but only at the right and bottom edges (the left/top clamp is overwritten in the
  source). Hidden when the point is behind the camera or while docking. Moving it with Location has no
  effect; move its CHILDREN instead.
- **Reticles** | ShipReticle.Reticles — the aiming reticle (64x64, `p,p` packing). Each `Image` child is one
  preset; Options picks child **by index** (file order). Pages are not counted, so companion pages can stand anywhere, but an
  **Ellipse directly in `Reticles` is counted** (it is a kind of Image): put ellipses into a companion page. The saved
  choice is a number, limited to the last preset. After adding, removing or reordering presets it can point at another one:
  tell the player the new number. Code hides all presets and then shows the chosen one, so its `OnShow` always runs. Presets draw through `RStyleDefault` 9-slices
  `/Styles.space.reticles.<e|h|g|f|d|e|j>.rs_default` (ui_styles.inc → texture ui_space_hud).
  Some clients (Legends) let the player choose the reticle's colour and then ignore the file's `Color`; the public
  client has no such option. Ask before editing it, and preview the player's colour with scenario `set`.
- **SpeedGauge** | ShipReticle.Gauges.SpeedGauge — the LEFT cyan arc (gauge 0.31→0.67 turns, Thickness 11,
  #24DEFF). Fill = current speed / max speed. The yellow **tick** (#FFAC00, Thickness 9) marks the throttle
  setting. **text** (below the reticle) = speed x10. Red **overdrive** arc appears above max speed.
  - **The tick is worked out from the gauge's own angles** on all three arcs: `ArcBegin + (ArcEnd - ArcBegin) x value`, +-0.0075. Whoever
    changes these angles moves the tick, even if only for one frame (format.md 8e).
  - **The tick is only right for the pilot.** Code takes the throttle from the `PlayerShipController`, which only the pilot's client has;
    for gunners and other crew it is 0, and the tick stands at the start of the arc *(seen in game)*. No .inc can show them the pilot's
    throttle. Arc and number are right for everyone.
  - **The maximum leaves out the wings**, so with open wings the arc stops about 5 % short of the tick at full throttle. Reason and cure:
    shapes.md 4, "The speed arc stops short of the tick" (`speedgauge.py`).
- **WeaponGauge** | ShipReticle.Gauges.WeaponGauge — the RIGHT red arc (gauge 0.17→-0.07, i.e. from lower
  right up past 3 o'clock; #FF2D2D). Fill = weapon capacitor energy. The tick (hollow red rectangle at the
  top end, Thickness 17; hollow because `LineSegments='1'` = 1-px outline mode) sits at the current energy; text top-right = capacitor energy.
- **BoosterGauge** | ShipReticle.Gauges.BoosterGauge — the short GREEN bar at the bottom-left end of the speed
  arc (gauge 0.31→0.35, #1AFF00); text (bottom-left) = booster energy. Whole page hidden when no booster is
  installed. Its fill is energy x condition of the booster, its tick the bare energy: a damaged booster shows a gap between the two.
- **center.leftglow / rightglow / backglow** — the cyan hooks and soft glows at the arc ends (ui_space_hud,
  some additive, some mirrored via reversed SourceRects). Static.
- **Weapons.weapon0** — hidden template (weapon slot readout).
- Gauge mechanics (CuiArcGauge): `gauge` Percent = current/max (+0.005); `tick` ArcBegin/ArcEnd are rewritten
  each frame to a 0.015-turn sliver (its authored arc is ignored); `overdrive` shown only above max.
  The stock arcs use texture `ui_space_gauge_square` stretched over each segment. Clean ends, ticks and borders:
  `shapes.md` section 4. Bars with straight ends: section 3.

## ui_hud_space_radar.inc — space, ship (radar)

- **radar** | /HudSpace.radar — the radar window (authored 128x142, MaximumSize 256x256, aspect locked).
  Movable/resizable; the player's saved position wins (give it as scenario `place`).
  Text **Range** ("4096") = radar range in metres (64..8192; zoom buttons or Ctrl+wheel halve/double it).
  **Coord.long/height/lat .text** = ship x / y (elevation) / z, left to right.
  **altRadarFg.stations.*** = top-left station icon (pilot / operations / gunner / autopilot, one visible).
  **altRadarFg.ZoomTop / ZoomBottom** = the "+" / "−" buttons top-right.
- **pages** | radar.pages — radar styles. Public client builds a radar for each child named radarSpherical,
  radarSpherical2, radarPlanar, **in file order**, and Options' radar index picks among those.
  `radar3d` and `radarSpherical_save` have no public mediator (Legends-specific or unused). Reordering
  these pages changes every player's selected radar.
- **radarSpherical** (the default style) | radar.pages.radarSpherical.inner.square
  - **shields** page (blue, #2DBBFF outer / #00B1F4 inner, Thickness 7–8, 125x116): the large ring.
    LTshield 0.55→0.75 (upper-left), RTshield 0.95→0.75 (upper-right) = **front shield**; LBshield 0.45→0.25,
    RBshield 0.05→0.25 = **back shield**. Each Percent = shield HP %, anchored at the 3/9 o'clock end, so a
    damaged shield retreats from the top/bottom toward the sides. Overcharged shields run
    `/effectors.color.cycle.bgtint.blueGreen` (BackgroundTint, #2DBBFF ↔ #00FF00, Speed 1 ≈ 1 s per swing) on
    this page. **Finding: in Legends' files the shields page has no background (BackgroundOpacity 0) and
    ellipses ignore inherited tints, so the overcharge cycle is invisible.** To make it visible, give the
    shields page `BackgroundOpacity` > 0 with an `RStyleDefault`/glow (its tint then cycles), or point
    `shieldOverDriveEffector` at an effector without `BackgroundTint` and add a tinted Image under the page.
    Preview with scenario `"shield_overcharge": true` and `render.py --animate 3`.
  - **armor** page (red #FF0000 outer / #E75701 inner, Thickness 8, 51x48 in the middle): LT/RT = **front
    armor** (ship slot armor_0), LB/RB = **back armor** (armor_1), same anchoring rules.
  - **radarGlow / compassTop** (x2 each): the radar frame and glow, texture `ui_space_radar_horizontal_small`
    (one additive copy for glow). Includes the arrow tips at the ring ends. Drawn ABOVE the rings
    (they come earlier in the file).
  - **blips** page (hidden): templates only. A runtime BlipPane takes this page's rectangle and draws:
    - position: see "What a position on the spherical radar means" below.
    - colour (C++ CuiGameColorManager, not the .inc): white = NPC/ally, cyan #00CCDD = players,
      yellow #FFDD00 = attackable neutral, red = can attack you, green #00FF00 = group, pink #FF44CC = group
      leader, light green = mining asteroids, grey = corpses, purple = faction. A server's client may recolour.
    - size, set by code (`Size` in the file is ignored): 7 units close → 3 at radar range; x2 for waypoints and
      brackets; x2 in every other 0.2 s phase while that object has hit you
      lately (3 s per hit, at most 15 s); limited to 3..19; then x2 again for
      capital ships and stations, which use **blip_structure** (square). Your target gets **blip_bracket**.
    - shapes: blip_default / blip_structure / blip_corpse / blip_group / blip_bracket / blip_waypoint use
      `Style='images.blips.*'` → ImageStyles in radarSpherical.images (texture ui_space_hud: default_small
      400,39–408,46; structure 401,47–409,54; corpse 400,55–408,62; waypoint 400,62–408,70; bracket
      399,99–408,107); blip_group uses `/Styles.Icon.Misc.star` (ui_rebel_icons). **To restyle blips, edit
      those ImageStyles (SourceRect) or the blip images' Style**, not the blips page. `scripts/atlas.py` shows
      unused shapes in the atlas you could point them at.
  - **Removing art**: CodeData may bind elements that look decorative (e.g. `radarCompassTop` → `inner.square.compassTop`).
    The public space radar does not read that key (the ground radar has the same one), but another client build may, and a
    failed required lookup crashes it. Leave a hidden stand-in of the **same type and name** without a texture. The same goes
    for pages behind keys like `shieldPage`: empty them, do not delete them. Never wave validate.py's ERROR through.
- **radarSpherical2** — same plus inner speed / boost / weapon arcs (speedCurrent, speedBoost, weaponCurrent).
- **radarPlanar** — flat, tilted radar (SwgCuiSpaceRadarPlanar). Every object within radar range (no faction
  filter, your own ship included) gets a clone of **blipHead** (the authored image, **no IFF colouring**: all
  blips look alike) and of **blipTail** (a Page forced to 1 px wide = the height line). Projection: the
  object's position in your ship's frame is rotated by a fixed view (yaw 30°, pitch 30°), then
  x = W/2·(1 + x'/range), y = H/2·(1 − y'/range) inside the radarPlanar page. The head's TOP-LEFT sits at that
  point; the tail runs between the head and the object's projection on your horizontal plane (y = 0),
  offset by half the head's width. Clones live in a UIGBuffer appended to the page, so they draw **under**
  the page's art, sorted by height (higher objects on top). Edit blipHead's Style/Size to restyle all blips;
  blipTail's BackgroundColor/Color sets the line colour.

### What a position on the spherical radar means (`convertToWidgetSpace`)
- Direction from the centre = direction of the target seen from the ship (up = above you, right = to your right).
- Distance from the centre = **angle off the nose**, linear: `r = 0.45 x width x angle / 180°` (width of the `blips` page).
  It is not the distance to the target.
  - centre: dead ahead; `0.225 x width`: exactly beside, above or below you, so this circle separates "in front" from
    "behind"; `0.45 x width`: dead astern, where a small movement makes the blip jump around the rim.
  - Blips are also kept within `1.34 x 0.45 x width - 15` units, which matters only when the page is under about 97 units wide.
  - A target exactly on the nose (within about 0.02°) can flash at the rim: the code then skips the angle and uses 180°.
- `radarSpherical2` uses the same formula, `radarPlanar` a tilted plane.
- **Guides** (rings, crosshairs): put a page with Ellipses into `inner.square`, *after* `blips`. Code inserts the blip pane
  right behind `blips`, so later children are drawn below the blips. Fix the window size (next section), because
  `Thickness` does not scale.
- **What is on screen** can be drawn as an outline: a point (x, y) px from the reticle lies about `atan(hypot(x, y) / f)` off
  the nose. Get `f` from a screenshot: `f = pixel distance / tan(angle)` for a marker whose angle is known from the radar or
  from coordinates. It holds for one resolution and field of view, for far targets, with the camera looking along the
  nose. The outline is barrel shaped, not a rectangle.

- **How see-through the contacts are** is not in the file. `radarSpherical` draws them with `hudOpacity` from the client's *config file*
  (default 1; the slider in the options does not change it), `radarSpherical2` with a fixed 0.8. The opacity of the pages around them
  does not count.

### Changing the size of the radar and its blips
- Positions scale with the `blips` page, so enlarge the whole chain: window → pages → style page → inner → square → blips.
  Raise `MaximumSize` / `MinimumSize` along it.
- The player's saved window size wins over the file, but it is clamped to `MinimumSize` and `MaximumSize`. When the size changes,
  up **or** down, set `MinimumSize` = `MaximumSize` = `Size`. The window can then no longer be resized by hand, which is what
  fixed-size art inside it needs. The saved position stays.
- To scale the blips themselves by k, multiply the size in the blip image's `OnSizeChanged` and re-centre the picture in its
  ImageStyle, because code places the top-left corner for the unscaled size. For k = 3:
  ```
  OnSizeChanged='SizeX == SizeY ? SizeX = SizeX * 3
  SizeY = SizeX - 1'                      (on the blip image)
  OffsetProportional='-34,-34'            (on its ImageStyle)
  ```
  Code always sets square sizes, so "not square" means "already scaled". Offset = `-100 (k-1) / (2k)` %, rounded away from
  zero. Decimal factors work; the size is cut to a whole number. A blip whose style lives in another file needs an
  ImageStyle of its own, or every other user of that style shifts too.
- Do not use `MinimumSize` on a blip: it removes the distance cue and the blink. An Ellipse cannot replace a blip image, because it
  ignores the canvas colour and the faction colour would be lost.

## ui_hud_space.inc — AllTargets (space, ship): arrows, brackets, indicators

- **AllTargets itself** is a full-screen page that SwgCuiAllTargets::update **re-centres on the reticle point
  every frame**, so every Center()ed arrow below orbits the reticle, not the middle of the screen.
- **SampleArrow** | HudSpace.AllTargets.SampleArrow.n — the arrow on the reticle's edge that points at your
  target when it is off-screen (the target arrow). Template page 194x194, hidden; arrow image `n`
  (style arrow_n → **texture ui_rebel_final** 474,282–486,301) sits top-centre, and the client rotates the
  whole page (turns, clockwise from up; rotation = atan2(x, y) of the target in camera space). Fades:
  OnEnableEffector `/effectors.opacity.fast.fadefull`, OnDisableEffector `/effectors.opacity.slow.fadeout`.
  Public-client detail: the space mediator rotates a separate page `sampleTargetArrow` (absent from the Legends files,
  whose client does this its own way) and makes one `turretTarget` copy of SampleArrow per gunner target
  (T_turretTarget colour, squared). The base class copies SampleArrow as `arrowCombat` (T_combatTarget, 1.5x) and, only
  with the client setting `drawTargetArrow` (off by default), as `arrowTarget` (T_target colour, squared).
  Preview: scenario `"target_arrow": 0.3` (and `"turret_arrows": [0.6]`).
- **DamageDirectionArrow** | HudSpace.AllTargets.DamageDirectionArrow.n — red arrows showing attackers.
  One copy per attacker, 250x250 page centred (on the reticle point, see above), rotated toward the attacker,
  shown while it is off-screen (or always with the "visible enemy damager arrow" option), hidden when the
  attacker is your target, all disabled by the "damager arrow" option. Arrow image: style arrow_n
  (ui_rebel_final 476,317–508,326), itself rotated -0.25 inside the page. Preview: `"damage_arrows": [0.85]`.
- **targetLeadIndicator** | HudSpace.AllTargets.targetLeadIndicator — the "= • =" aim marker: where to shoot
  so your shots meet the target (its lead point, projected; smoothed over ~1 s). RStyleDefault
  `/Styles.space.reticles.k.rs_default`. Hidden for stations and static asteroids.
  The public client swaps it for `targetLeadIndicatorOutOfRange` when the target is beyond weapon range or
  closer than 32 m + your ship's radius. Some files contain both, others only the first, so look in the user's file. In the
  public files both are 46x44 with the same picture; the second is weaker (`BackgroundOpacity` 0.40). Code places both by their
  centre every frame, on whole units, and shows one of them.
  - **Its colour is the file's.** Code sets neither colour nor opacity, and files differ: green (`#62FF62`) in some, two reds in newer
    Legends files (`#FF6262` in range, `#FF0000` out of range). The colours measured in game were those of the file. So look at `Color`
    in the user's file before you assume that a client recolours the marker.
  - **Extras around it** (a frame, a dark edge): a page that follows it, format.md 8e. With both elements in the file give each its
    **own** follow page: code sets "out of range" first and "in range" second, so when the target leaves the range a shared page
    is shown and hidden again at once.
  - **To redraw it**, measure the strokes in the user's own texture: they do not sit symmetrically on the unit grid. In one stock picture
    (46x44 units) they were 8 long, starting at the picture's edges, in pairs at y = 19.3 / 24.7 and x = 20.4 / 25.4, with the dot at
    (23.3, 22). The strokes of such a pair are too close together for two borders each, so move them apart. How to put your own drawing
    in its place: format.md 8e.
  - Preview: `"lead_indicator": [x, y]`, `"lead_out_of_range": true` for the second one, `"lead_color": "#E85252"`. Positions are
    whole units, so compare with a screenshot only to the nearest unit.
  **LeadIndicators** (hidden, images 0..7) holds alternative lead-marker presets.
- **waypointIndicator** | HudSpace.AllTargets.waypointIndicator — one copy per active waypoint, centred on the
  waypoint's projected position, **tinted with the waypoint's colour** (page Color), child `textDistance` =
  "NNNm" (hidden when very close). Preview:
  `"waypoints": [{"screen": [x, y], "distance": 1200, "color": "#00FF00"}]`.
- **MissileLock** | /HudSpace.MissileLock (Legends-only, bound by AllTargets' `MissileLockIndicator` key) — red
  triangle (#F00C00 lines). Probably Legends' missile-lock display; its behaviour is not in the public source.
  `weaponConvergenceIndicator` (another Legends key) points at no element.
- **SampleReticle** (131x131, `out`/`in`/`text` children) — the public client copies it as `lookAt` (green)
  and `combat` (red) but never positions them: dead in space. **It is NOT the bracket around ships.**
- **SampleStatus** — per-object mini status template (ground-style; ships are skipped unless the
  "draw network ids" debug option is on). **sampleVirtualJoystickImage** — mouse-steering trail
  (ui_simjoystick_00, additive), fades when the mouse stops.

## Drawn by the engine, NOT by any .inc (cannot be edited in UI files)
- **Brackets around ships** (SpaceTargetBracketOverlay, clientGame): four corner brackets, 1-px lines, around
  every ship's projected centre (capital ships: the `bridge1` hardpoint). Radius = projected size of the ship
  (box (w+d+h)/6), clamped to 10–100 px; arm length = radius x 0.33. Colours (alpha 192): enemy **red**,
  mission-critical enemy **orange**, mission-critical friend **cyan**, group leader **purple**, group member
  **green**, everyone else **blue**; the ship you are talking to gets an extra **white** bracket (+5 px); the
  targeted component a **yellow** one. Your target's brackets pulse toward white (0.5 s) and get small
  triangles at each corner (size radius x 0.33, 10–20 px). When the target is off-screen a triangle at the
  screen edge (20 px inset) points to it. Hidden with the HUD.
- **Missile target-acquisition circle** (SwgCuiAllTargetsSpace::updateOnRender, debug-flag controlled): a
  circle around the reticle point sized from the missile's acquisition cone; green double ring = locked,
  yellow = acquiring, red = not locked.
- The 3D ship, the cockpit, nebulas and lasers.
Previews can draw the brackets and circle for context (scenario `brackets`, `missile_acquisition`); they are
marked as engine overlays and are not affected by any edit.

## ui_hud_space.inc — SelectionBoxPage (thick boxes around objects)
- **SelectionBoxPage** | /HudSpace.SelectionBoxPage (CodeData `selectionBoxPage`, SwgCuiHud) — unlike the brackets above this **is** a UI
  page: soft corner pieces around mission-critical ships, group members and the object under the cursor.
- The page itself is a hidden template. Code copies it at start-up: `hover` (object under the cursor), `target` and `assist` (ground
  scenes), and many `mission_group` (mission-critical ships and group members in space).
- What code sets: `Opacity` 1 on every direct child, the rectangle of each copy every frame (never below the page's `MinimumSize`), and
  colours. `hover` gets the page colour #00FF44, which tints pictures but no ellipse. The ship boxes get the client's colour for
  group, group leader or the kind of target, on the page **and on everything in it**, on every update.
- What stays yours: the shape, sizes and packing of the parts, textures, `InnerRadiusColor`, `BackgroundColor`, `BackgroundOpacity`.
- Preview: `"selection_boxes": [{"screen": [x, y, w, h], "kind": "hover"}]`, kinds `hover`, `group`, `groupleader`, `combattarget`.
- **"The boxes around ships" can mean either kind.** Ask for a screenshot: thin 1 px corner lines cannot be changed by any .inc, thick
  soft corners can.

## ui_hud_space.inc — SpaceTarget (target info panel)
- **SpaceTarget** | /HudSpace.SpaceTarget (CodeData `targetspage`) → SwgCuiTargets; its `status` page
  (`pagestatus`) → SwgCuiStatusSpace. Movable window (saved position wins). Authored 200x160,
  MaximumSize 200x217.
- Layout is **Composite**-driven: `status.comp` (vertical, Fill) stacks name / type / difficulty / component lines
  and the `shield` / `armor` / `system` / `chassis` rows (each a horizontal Fill composite: label + value), then
  `bottomBar` (horizontal Constant composite of action buttons: follow, match speed, comm, dock, inspect,
  cargo). Rows re-pack when hidden (`OnShow/OnHide = parent.pack=t`). To add/reorder rows, change the ORDER
  of composite children; their Location along the stack is ignored.
- Texts set by code (SwgCuiStatusSpace): targetName = `\#ffffff(NNNm)\#. ` + name, four times a second (the distance is
  forced WHITE by an inline colour code, the name uses the text's colour; ground targets in atmospheric flight get a plain
  `(NNNm) name`), targetType, targetDifficulty 'Tier N',
  targetComponent. Percent rows = integer, rounded down: shields = mean of front/back shield ratios, armor =
  mean of front/back armor, systems = summed hit points of every installed non-armor component / their max,
  chassis = chassis ratio; mining asteroids show N/A or hide the rows.
- **Colours come from the palette**, not code: labels have `PalText='text1'`, values `PalText='contrast1'`,
  component line `contrast2`. So their colours change with the player's palette (Alpha_Blue: labels #88D2FF,
  values green); sampling these two colours in a screenshot is how `scripts/palette.py match` identifies it.
- **Target distance in another place**: only this text carries it, and it stays after the target is cleared (the panel is
  hidden then).
  - Do not re-bind `targetName`, the panel would lose the name. Copy the text with a relay script that runs every frame
    (format.md 8e), and copy `visible` from both the panel and its status page.
  - To show only the distance: a Text a little wider than `(NNNNm)`, one line high, **no** `MaxLines`,
    `TruncateElipsis='false'`. The name wraps to line 2 and is cut off. A very short first word can still fit beside a
    two-digit distance.
  - The brackets and the `m` are part of the string, and scripts have no substring function. A `TextStyle` with only digits and
    a very wide space would drop them (missing glyphs are skipped); untested in game.
- Faction emblem (imperial/rebel/hutt/... `ui_space_faction_*.dds`, PalColor icondefault) shown per target faction.

## ui_hud_space.inc — missileCount
- **missileCount** | /HudSpace.missileCount → SwgCuiSpaceMissileCount: `m1`, `m2`, `counter` pages, each with
  `name` + `value` texts ('m1: N', 'cm: N'). Legends binds 2 missile slots + 1
  countermeasure (`nameMissileLaunch1/2`, `valueM1/2`, `nameCounterMeasures`, `valueCounterMeasures`); the public
  client looks up 4 + 2 numbered slots. Keep the CodeData keys of the user's own file intact.

## Component fly-outs (FlyAway, SwgCuiSpaceFlyOutPage)
- Buttons `buttonArmor`, `buttonCapacitor`, `buttonEngine`, `buttonWeapon`, `buttonShield`, `buttonReactor`,
  `buttonCargo` (one per ship slot; per-slot buttons registered by CodeData). When a component is damaged
  (any change of 0.1% or more) or repaired (10% or more, to avoid ticking up), a copy of the `popOut` template is
  placed at that button's Location: percent text "NN%" coloured **red on damage, green on repair** (set by
  code, so its file colour is ignored), component name, slot name. It lives **3.5 s** (cargo 20 s) and is
  disabled 0.25 s before removal (so its OnDisableEffector fade plays). OnShowEffector plays a sound unless
  suppressed. Edit the popOut template's layout/fonts/background, not the colours of the percent text.

## Other space HUD pieces (brief)
SystemMessage (centre-top server messages; vertical Constant composite, Alignment Back = bottom-aligned),
missileLockOnYou (IncomingMissile warning: SwgCuiHudSpace shows it for 3 s (c_blinkDecaySeconds) when a
missile is fired at you and runs `missileLockOnYouDeformer`, a DeformerWave that shakes it; its
IncomingMissile text has `OnEnableEffector='eSize'`, which resolves to nothing in the Legends files, so it does nothing;
scenario key `missile_lock`), Damage
(full-screen hit flash template), ButtonBar and Toolbar (included files), GroupStatus (group member ships),
chat window (ui_hud_space_chat_window.inc).

## Options that change the space HUD (CuiPreferences)
reticleSelect (index into ShipReticle.Reticles), radarSelect (index into the KNOWN radar pages), paletteName
(space palettes need SpaceEnabled, else Alpha_Blue), hudOpacity (0.1–1.0, workspace windows),
targetArrow / damagerArrow / visibleEnemyDamagerArrow, showWaypointArrowsOnscreen, showGroupWaypoints,
showRadarNPCs, showObjectArrowsOnRadar, renderVariableTargetingReticle. Window positions/sizes are saved per
player and override the .inc.

## Visibility per ship/station
`datatables/space/ship_station_hud_elements.iff` (dsrc sku.0/sys.shared/compiled/game/datatables/space/
ship_station_hud_elements.tab): rows of chassis (CRC of the chassis name), station, element (a CodeData key
on /HudSpace), enabled. SwgCuiHudSpace applies it on activation. In public dsrc it only lists the multi-crew
ships **player_yt1300, player_decimator, player_ykl37r**: pilot and gunner get ShipReticle + Radar, no Toolbar /
Flyout / mfdstatuspage; operations gets RadarPage + Radar + Toolbar + Flyout, no ShipReticle. If an element is
"missing" for one ship or station only, check this table (a server may have its own) before editing the .inc.
