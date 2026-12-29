<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# overview: from a scene to a game

Mixar has a game engine built in. The open Blender scene **is** the level: you
say which object is the car, which is the ground and where the finish is, and
the engine builds a browser game with real physics, a camera, a HUD, sound and
menus. Nothing has to be installed and no engine code has to be written.

A game is made of three things:

- **Entities**: scene objects with *components* (`vehicle`, `body`, `trigger`...).
- **The document**: title, rules, HUD, camera, look. One per scene.
- **Scripts**: small JavaScript files, only for what the first two cannot do.

All of it is saved in the .blend and follows undo.

## The workflow

1. **Build or generate the scene at real size.** 1 unit is 1 metre: a car is
   about 4 m long, a person 1.8 m, a road 8 to 12 m wide. The ground is a real
   mesh, larger than the area of play. Keep the player's model one hierarchy:
   everything that moves with the car is a child of the car.
2. **Set up the player**: `setup_vehicle` or `setup_character`. When there is nobody
   to drive or walk (a shooting gallery, a point-and-click, a puzzle board, something
   to look at), `configure_game({"player": False})` instead.
3. **`setup_world()`**: makes everything else solid. Run it *after* the player.
4. **Markers, rules, HUD**: `add_marker` for the start, checkpoints, coins, the
   goal; `configure_game` for the rest.
5. **Scripts**, only if components, actions and rules cannot do it.
6. **`validate_game()`**, and fix every error.
7. **`build_game()`**.
8. **`start_playtest(steps)`**, poll `playtest_status`, and **read the result**.
9. Fix what is wrong, then repeat 6 to 9 until the playtest shows a good game.
10. **`preview_game()`** opens it in the user's browser.
11. **`start_game_publish()`** only when the user asks for a link. The user has
    to approve it in the app.

A build that succeeds proves nothing about the game. Steps 8 and 9 are the work.

## A complete driving game

The scene holds `Car` (a model whose nose points to -Y, with four wheel objects
under it), `Ground` (a 400 m plane) and `Ramp`.

```python
setup_vehicle("Car", front="-Y", preset="rally")
setup_world()

add_marker("spawn", "Start", [0, 0, 0.3])
add_marker("collectible", "Coin_1", [0, -20, 0.8], value=10)
add_marker("collectible", "Coin_2", [0, -35, 0.8], value=10)
add_marker("goal", "Finish", [0, -60, 2.5], size=[12, 2, 5])

configure_game({
    "title": "Desert Dash",
    "description": "Grab the coins and reach the gate.",
    "rules": {"mode": "reach_goal", "time_limit": 60},
    "hud": {"score": {"label": "Coins"}, "timer": True},
    "settings": {"render": {"sun": {"elevation": 35, "azimuth": 60}}},
})
validate_game()   # {"ok": true, "ready": true, "errors": [], "warnings": []}
build_game()      # {"ok": true, "build_id": "...", "player": "Car", ...}
```

Then play it. The car starts at the origin and the gate is 60 m ahead, so full
throttle for eight seconds should win:

```json
[ { "set": { "throttle": 1 }, "seconds": 8 } ]
```

A good result says `state: won`, `collected: 2`, `no errors`, and that the car
moved forward and is upright. If it says anything else, the topic `playtest`
goes from each bad result to its fix.

## Directions and units

- You work in **Blender space**: Z is up, metres, degrees. `setup_*` and
  `add_marker` take Blender coordinates and convert them.
- Two places use the engine's own space, where **Y is up**: vectors inside
  components, actions and settings, and everything a playtest reports. Blender's
  `(x, y, z)` is `[x, z, -y]` there. "3 m up" is `[0, 3, 0]`.
- A model's front is **-Y** by Blender's convention. A car facing -Y drives
  towards smaller Y, and its left is +X. If the nose points elsewhere, say so:
  `front="+X"`.

## Every function

Each one returns `ok`. When it is `false`, `error` says what to do. `warnings`
are worth reading: they name what will look or feel wrong.

| To | Use |
|----|-----|
| Read this reference | `guide(topic)` |
| See what is there | `game_status()`, `list_scripts()`, `read_script(name)` |
| Set up | `setup_vehicle`, `setup_character`, `setup_world`, `add_marker`, `set_entities`, `configure_game` |
| Script | `write_script`, `delete_script` |
| Check and build | `validate_game`, `build_game` |
| Play | `start_playtest`, `playtest_status`, `playtest_frame`, `preview_game`, `stop_preview` |
| Hand over | `export_game_zip`, `start_game_publish`, `game_publish_status`, `unpublish_game` |

## What to read

| Topic | For |
|-------|-----|
| `workflow` | recipes: driving, race, collecting, reach the goal, platformer, shooting gallery; the checklist before you say it is done |
| `authoring` | every setup function with its arguments, results and an example; every component and action in short |
| `playtest` | writing steps, reading results, from a bad result to a fix |
| `manifest` | `configure_game`: settings, light and look, HUD, screens, theme |
| `vehicle` | the car: what the model needs, presets measured, `tune`, surfaces |
| `character` | somebody on foot: walking, jumping, slopes, animation clips |
| `physics` | bodies, colliders, sensors, collision events |
| `gameplay` | every component and action in depth: coins, doors, lifts, hazards, spawning |
| `rules` | the modes, winning and losing, laps, lives, respawning, variables |
| `camera` | the camera modes and their settings |
| `input` | keys, gamepad, touch, bindings of your own |
| `scripting` | the script API, with examples that run |
| `publish` | the link to play: approval, status, limits |

For a new game read `workflow` and `playtest` first, then the topic of the player
(`vehicle` or `character`), or `input` for a game with no player; look the rest up as
you need it.
