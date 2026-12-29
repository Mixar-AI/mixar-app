<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# manifest: the game's settings

A build holds one `game.json`, written by `build_game()`. You never edit it:
`configure_game(patch)` sets the sections below, `set_entities` the entities.
Every field is optional and has the default shown. In `configure_game`, `null`
deletes a key, which brings its default back.

```json
{ "title": "Canyon Run", "camera": { "mode": "chase", "distance": 7 },
  "rules": { "mode": "race", "laps": 2 }, "hud": { "speed": "kmh" } }
```

Lengths are metres and angles degrees unless noted. The manifest is in glTF
space (Y up; Blender's `(x, y, z)` is `(x, z, -y)`). Only the `location`, `size`
and `rotation` of `add_marker` and the arguments of the `setup_*` functions are
Blender's and are converted. Every vector you write inside a component (also with
`set_entities`), an action or `settings` is glTF space already and is used as it is.

A game ships its scene, its scripts and the engine, and no other file: there is
no setting for a sound, a picture or a font of your own.

## Top level

| Field | Default | |
|-------|---------|--|
| `title` | the scene's name | shown on the tab and the title screen |
| `description` | `""` | shown on the title screen |
| `player` | automatic: the entity tagged `player`, or the only one that is driven or walks | an entity's name; `false` for a game with nobody to drive or walk (a shooting gallery, a point-and-click, a puzzle board). In `game.json` that is `null` |

## `settings`

```json
{
  "physics": { "hz": 120, "gravity": [0, -9.81, 0] },
  "render": {
    "shadows": true, "exposure": 1.0, "tone_mapping": "agx", "bloom": 0.0,
    "sky": "auto", "sky_color": "#87b5e5",
    "sun": { "elevation": 45, "azimuth": 30, "intensity": 3.0, "color": "#fff4e0" },
    "fog": null, "environment_intensity": 1.0, "quality": "auto"
  },
  "audio": { "volume": 0.8 }
}
```

- `physics.hz`: 30 to 480. Leave it at 120 with a vehicle.
- `tone_mapping`: `agx` (soft, filmic), `aces` (contrasty), `neutral` (colours
  as made), `none`.
- `sky`: `procedural` draws a daylight sky that follows the sun; `color` fills
  with `sky_color`; `none` leaves black; `auto` is `procedural`.
- `sun`: leave it out and the engine adds one **only when the scene has no light
  of its own**. Give any part of it and the engine always adds this sun, beside
  the scene's lights. `false` means never. `azimuth` 0 is towards +Z, 90 towards +X.
- Lights in the scene keep their Blender strength. The strongest sun casts the
  shadows; point and spot lights cast none.
- `environment_intensity`: how much the sky lights the scene. Raise it when
  shadows are too dark.
- `bloom`: 0.2 to 0.6 makes bright and emissive surfaces glow. It costs speed.
- `fog`: `{ "color": "#c8d6e5", "near": 50, "far": 450 }`, or
  `{ "color": "#c8d6e5", "density": 0.01 }`.
- `quality`: `low`, `medium` or `high`. `auto` picks by the player's device and
  steps down once if frames are slow.

## `camera`

`{ "mode": "chase", "target": "Car", "fov": 55 }`. Left out, `mode` follows from
the player, `target` is the player and `fov` suits the mode.

| `mode` | Use | Default for |
|--------|-----|-------------|
| `chase` | behind a car | a player with `vehicle` |
| `third_person` | round a character, turned with the mouse | any other player |
| `first_person` | through the player's eyes | |
| `orbit` | slowly round the target or the scene | a game with no player |
| `top_down` | from above | |
| `fixed` | from a camera in the scene; `node` names it | |

`distance` and `height` place the camera behind its target; left out, they are
fitted to its size.
`modes` lists what the C key goes through; `far` (4000) is how far it sees. Topic
`camera` has every setting of every mode.

## `rules`

`{ "mode": "free", "laps": 3, "time_limit": 0, "target_score": 0, "lives": 0, "fall_y": -30, "countdown": 0, "on_time_up": null, "on_win": [], "on_lose": [] }`

- `mode`: `free`, `race`, `time_trial`, `collect`, `reach_goal`, `survive`.
- 0 means no limit for `time_limit` (seconds), `target_score` and `lives`.
- `on_time_up`: `"win"` or `"lose"`. Left out, the mode decides, and most lose. `"win"`
  is for a score attack, as many points as you can in the time (topic `rules`).
- `target_score` counts the variable `var`, which is `"score"`.
- `countdown` is 3 seconds in `race` and `time_trial`; no other mode has one.
- Below the height `fall_y` the player loses a life and respawns.
- `on_win` and `on_lose` are action lists.

Topic `rules` has each mode in full.

## `hud`, `screens`, `theme`, `input`

- `hud`: widgets show by themselves when they fit the game: `speed` with a
  vehicle, `timer`, `lap` and `waypoint` in a race, `lives` and `health` when used,
  `score` from the first point, `left` (how many are left) when everything has to
  be collected. Set one to `false` to hide it or `true` to show it.
  `speed` is `"kmh"`, `"mph"` or `"ms"`; `timer` is `"up"` or `"down"`; `score` may be `{ "label": "Coins", "var": "coins", "target": 10 }`;
  `vars` shows more values, `{ "fuel": "Fuel" }`; `hint: false` hides the controls
  at the start, a line of text replaces them; `controls` replaces the list of keys,
  `[{ "keys": ["H"], "does": "Horn" }]`.
- `screens`: `{ "title": true, "pause": true }`. With `title: false` play starts
  as soon as the game has loaded. `win` and `lose` may be `false`, or
  `{ "title": "Well driven", "message": "..." }`.
- `theme`: `{ "accent": "#7F9B78", "background": "#0F0F0F", "font": "system-ui, sans-serif" }`.
- `input`: `{ "actions": { "horn": [{ "keys": ["KeyH"] }, { "gamepadButton": 1 }] } }`
  adds an action or replaces a standard one's keys. Keys are
  `KeyboardEvent.code` names. `"pointer": "aim"` makes the mouse a crosshair. Topic `input`.

## Entities

Each entry has an `id` and one source for its object:

```json
[
  { "id": "Car", "node": "Car", "tags": ["player"], "components": { "vehicle": {} } },
  { "id": "Floor", "primitive": { "shape": "box", "size": [40, 1, 40], "color": "#5d8147" },
    "transform": { "position": [0, -0.5, 0] }, "components": { "body": {} } },
  { "id": "Start", "transform": { "position": [0, 1, 0], "rotation": [0, 0, 0, 1] }, "components": { "spawn": {} } }
]
```

- `node`: a Blender object of that name. Its place comes from the scene.
- `primitive`: `shape` box, sphere, cylinder, capsule, cone or plane, with `size`
  (box, plane), `radius` and `height`, `color`, `visible`. Scripts use this with
  `game.createEntity`.
- Neither: an empty point or volume, as `add_marker` makes.
- `transform` (`position`, `rotation` as a quaternion, `scale`) and `parent` (an
  entity id) apply to the last two only. A marker parented to an object in Blender
  gets both: it moves with that object, and is switched off or destroyed with it.
- `active: false` switches it off until `set_active`, or makes it a source for
  `spawn`.
- `tags`: any words; `player` marks the player. With `"player": false` that tag is
  left out of the build.

## When something is wrong

The engine does not stop for a bad value: it uses the default and logs a
warning. An entity with no id, a second one with the same id, or a file outside
the build is dropped and logged as an error. `validate_game()` finds most of this
before a build; a playtest's `errors` shows the rest.
