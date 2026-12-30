# swg-ui-inc

An experimental [Agent Skill](https://agentskills.io) that helps an AI agent edit **Star Wars Galaxies** UI files (`.inc` / `.ui`), check the result, and preview it without starting the game.

> [!WARNING]
> **Experimental. A starting point, not a finished tool.**
> - It was **only tested on space HUD elements**. Ground HUD, inventory, chat and all other windows are untested.
> - There are **no guarantees** that anything here is correct, complete or safe for your client. A broken UI file can crash the game.

> [!NOTE]
> **Author's note:** I have not read a single line of this skill. Treat it accordingly: read what you rely on, and don't assume that somebody has reviewed it.

![Animated preview of a custom space HUD: speed, capacitor and booster arcs, shield and armor rings, lead marker and radar](docs/images/full_hud.gif)

## What it can do

- **Edit** `.inc` files without touching anything else in them. They look like XML but are not, and ordinary XML tools damage them.
- **Validate** an edited file against the original: broken bindings, bad values, clipping, scripts that don't do what they seem to.
- **Preview** the space HUD as PNG or GIF in different states (damaged, boosting, overcharged) and compare it with a screenshot.
- **Draw** arcs, bars, arrows and borders, with or without new textures.
- **Explain** what a space HUD element is, what the game overwrites at runtime, and what no UI file can change.

One design in four game states, side by side:

![Preview sheet with four states of the same HUD: cruise, boosting and overcharged, pilot at full throttle, gunner](docs/images/preview_states.png)

## Examples

The pictures show custom space HUDs as **previews, not in-game screenshots**. In game, fonts and details differ. The HUD files themselves are **not included** in this repository.

![Animated center reticle with speed, booster and capacitor arcs and shield and armor rings](docs/images/center_reticle.gif)

| Radar | Off-screen target and damage arrows |
|:---:|:---:|
| <img src="docs/images/radar.gif" width="380" alt="Animated radar with contacts, range and coordinates"> | <img src="docs/images/arrows.gif" width="380" alt="Animated red and white arrows circling the reticle"> |

| Lead marker | Shield and armor rings | Crosshairs |
|:---:|:---:|:---:|
| <img src="docs/images/lead_marker.gif" width="270" alt="Lead marker in range and out of range"> | <img src="docs/images/shield_armor_rings.gif" width="200" alt="Blue shield ring around a red armor ring, filling and draining"> | <img src="docs/images/crosshairs.gif" width="200" alt="Seven crosshair styles in turn"> |

More in the **[gallery](docs/gallery.md)**: radar variants, and maps of which element sits where in the files.

### Reticle concepts

Design ideas an AI came up with after studying this skill.

![Six animated reticle concepts: Hexagon, Wings, Dogfighter, Flight instruments, Minimal, Orbits](docs/images/all_concepts.gif)

## Use

No game files are included. Give the agent:

1. the **whole UI folder** of your client (`ui_root.ui` and every `.inc`), not just the file you want to change
2. the **textures** the element uses (`texture/*.dds`)
3. for realistic previews, a **full, uncropped space screenshot** and your resolution

Then ask in plain words:

> Make the shield ring on my space radar thicker and show me before and after.

> Move the speed number inside the reticle. Give me three variants.

> What is the red triangle at the edge of my screen, and which file is it in?

Put the edited file back under its original name, keep the old one, and test it in game.

<details>
<summary><b>Run the scripts yourself</b></summary>

```bash
cd skills/swg-ui-inc

# check all tools on the built-in synthetic UI (no game files needed)
python3 scripts/selftest.py

# list a part of a file
python3 scripts/uiinc.py tree ui_hud_space_radar.inc --path radar.pages --depth 3

# check an edited file against the original UI folder
python3 scripts/validate.py --ui UI_DIR ui_hud_space_radar.inc=out/ui_hud_space_radar.inc

# draw a preview
python3 scripts/render.py --ui UI_DIR --tex TEXTURE_DIR --target /HudSpace.radar -o radar.png
```

Every script explains itself with `--help`.

</details>

## Known limits

- **Space only.** The skill's own description also mentions the ground HUD and other windows, but nobody has tested those. The check for lookups that crash the client only covers the space HUD, so "0 errors" on any other file says less than it seems.
- **Your client may differ.** The notes describe the public SWG-Source client, with many examples from SWG Legends files. Servers ship modified clients. When this skill and your game disagree, your game is right.
- **Previews are close, not exact.** Some elements are not drawn at all, and fonts are replaced if you don't supply them.
- **`speedgauge.py` in its present form is not confirmed in game.**
- **The self-test uses a small made-up UI.** Passing it does not mean that an edit works in your client.
- **Check your server's rules** before you use modified UI files.

## Repository layout

```
skills/swg-ui-inc/     the skill
  SKILL.md             instructions for the agent
  references/          file format, shapes, space HUD guide, data
  scripts/             parser, validator, renderer and other tools
docs/                  gallery and pictures (not part of the skill)
```

## License and disclaimer

[MIT](LICENSE) for the original work in this repository, provided as is and without warranty.

This is an unofficial fan project. It is not affiliated with or endorsed by Lucasfilm, Disney, Sony Online Entertainment, Daybreak, SWG-Source or SWG Legends. Star Wars and Star Wars Galaxies are trademarks of their owners.
