<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# gameplay: components and actions that make things happen

A component says what an object does; an action says what happens then. Every
`json` block here is a list for `set_entities`. What wins and loses the game is
the topic `rules`; `body` is in `physics`, and `vehicle` and `character` have
topics of their own.

**Vectors inside components and actions are engine space: metres, Y up.**
Blender's `(x, y, z)` is `[x, z, -y]`. A platform that goes 6 m towards
Blender's -Y and 2 m up, `(0, -6, 2)`, has `"to": [0, 2, 6]`. `add_marker` and
its `size` are Blender space and are converted for you.

## Placing and sizing

`trigger`, `checkpoint`, `goal`, `hazard` and `collectible` are *volumes*: they
notice what comes in and stop nothing.

```python
add_marker("goal", "Finish", [0, -60, 2.5], size=[12, 2, 5])
add_marker("hazard", "Pit", [0, -30, -3], size=[40, 40, 2], damage="respawn")
```

- As a marker: a box of `size` metres in Blender X, Y, Z, **centred** on the
  location, so a 5 m high gate on the ground is at Z 2.5. Default sizes:
  checkpoint and goal 12, 2, 5; trigger 4, 4, 3; hazard 4, 4, 1; collectible a
  0.6 ball. Scaling the Empty in the viewport resizes the volume.
- On a mesh object: a box round the mesh and its children, 0.1 m larger on each
  side. No volume is thinner than 0.2 m, so a flat pad works.
- **A volume is not solid**, and `setup_world` leaves such an object as it is.
  Add `"body": {}` to a lava floor the player should stand on.
- It notices the player and bodies that move, never `static` ones, and nothing
  while it is switched off. Make a gate as wide as the road and as high as a jump.
- To check one, playtest: `events` lists `trigger_enter` and `trigger_exit` for
  the player, `entity` being the volume (at most 24 in a run).

`filter` says who counts: `"player"` (the default), `"any"`, a tag, or an
entity's name.

## Components

### trigger: run actions when something comes in or goes out

`on_enter` [], `on_exit` [], `once` false (each list runs a single time),
`filter` "player".

```json
[{"object": "Bridge", "components": {"trigger": {"once": true,
  "on_enter": [{"do": "message", "text": "The bridge is falling!"}, {"do": "set_active", "target": "Plank", "active": false}]}}}]
```

### collectible: a coin, gem or key

`value` 1 (added to the variable `var`, "score"), `spin` 1.5 rad/s, `bob` 0.15 m,
`sound` "pickup" ("" for none), `respawn` 0 (seconds until it is back, 0 never),
`on_collect` []. Only the player takes it. With a `mover` it does not spin or bob.

```json
[{"object": "Key", "components": {"collectible": {"var": "keys", "on_collect": [{"do": "destroy", "target": "Door"}]}}}]
```

### checkpoint: a gate on the course, and where the player comes back to

`index` 0. `add_marker` numbers them 0, 1, 2 in the order you add them. In
`race` and `time_trial` they must be passed in that order; in the other modes
any one saves the place.

```json
[{"object": "Arch", "components": {"checkpoint": {"index": 1}}}]
```

### goal: the end

`on_reach` `[{"do": "win"}]`, `filter` "player". Your own list replaces the win,
so repeat it if the game should end. In a race it counts only after every
checkpoint.

```json
[{"object": "Flag", "components": {"goal": {"on_reach": [{"do": "add_score", "value": 100}, {"do": "win", "message": "Home at last"}]}}}]
```

### hazard: hurts, or sends back

`damage` 1, a number or `"respawn"`; `on_hit` []; `filter` "" (the player and
anything with `health`). It hits at once and again every second inside.

- A number with `health` on the visitor: takes that much.
- `"respawn"`, or no `health`: costs a life if `rules.lives` is set, then puts
  the visitor back at its last checkpoint or start.

```json
[{"object": "Saw", "components": {"hazard": {"damage": 2, "on_hit": [{"do": "message", "text": "Ouch", "seconds": 1}]}, "spinner": {"axis": [1, 0, 0], "speed": 6}}}]
```

### health: how much something can take

`max` 3, `var` "health" (the player's value, shown in the HUD), `on_zero`
`[{"do": "lose"}]`. At zero the player loses a life and is refilled when
`rules.lives` is set; `on_zero` runs only without lives. Anything else at zero is
destroyed, unless it has its own `on_zero`. There a bare `{"do": "respawn"}` puts
back the one at zero, with its health refilled, not what hit it.

```json
[{"object": "Hero", "components": {"health": {"max": 5}}},
 {"object": "Slime", "components": {"health": {"max": 2, "on_zero": [{"do": "add_score", "value": 50}, {"do": "destroy", "target": "self"}]}}},
 {"object": "Rival", "components": {"health": {"on_zero": [{"do": "respawn"}]}}}]
```

### spawn: where something starts

`for` "player", a tag or an entity's name. It is moved there when play begins,
facing the marker's Blender **-Y** (`rotation=90` faces +X). Without one, things
start where they stand in the scene.

```json
[{"object": "Rival_Grid", "components": {"spawn": {"for": "Rival"}}}]
```

### mover: a lift, a platform, a patrol

`to` (one offset) or `path` (a list of offsets), both **from where it stands**;
`speed` 2 m/s; `mode` "pingpong" (there and back), "loop" (round, back to the
start) or "once"; `pause` 0 seconds at each end (in a loop, at the start). With a
`body` it is solid and carries what stands on it.

```json
[{"object": "Lift", "components": {"body": {}, "mover": {"to": [0, 4, 0], "speed": 1.5, "pause": 1}}},
 {"object": "Guard", "components": {"mover": {"path": [[8, 0, 0], [8, 0, 8], [0, 0, 8]], "mode": "loop"}, "hazard": {}}}]
```

### spinner: turns for ever

`axis` [0, 1, 0], in the object's own space; `speed` 1 rad/s (6.28 is a turn a second).

```json
[{"object": "Windmill", "components": {"spinner": {"axis": [0, 0, 1], "speed": 0.8}}}]
```

### animation: play an action made in Blender

`clip` "" (the action's name; empty is the first that moves this object), `loop`
true, `autoplay` true, `speed` 1 (negative is backwards). A character's walk and
run belong to `character`, not here.

```json
[{"object": "Flag", "components": {"animation": {"clip": "Wave", "speed": 0.5}}}]
```

### sound: a sound in a place

`name`: `pickup`, `checkpoint`, `win`, `lose`, `click`, `countdown`, `go`, `hit`,
`thud` or `crash`; `loop` false; `volume` 1; `autoplay` false; `spatial` false
(true: louder when near). Without `autoplay` a script calls
`entity.get('sound').play()`. Engine, crash, pickup and win sounds play by
themselves. Browsers keep a page silent until the first click or key.

It is heard only while its entity is active. Switched off, it stops at once;
switched on again, a `loop` or an `autoplay` that was playing starts over.

```json
[{"object": "Siren", "components": {"sound": {"name": "countdown", "loop": true, "autoplay": true, "spatial": true, "volume": 0.5}}}]
```

## Actions

They run in order, in `on_enter`, `on_exit`, `on_collect`, `on_reach`, `on_hit`,
`on_zero`, `rules.on_win`, `rules.on_lose` and a script's `game.runActions`.

| Action | Does; defaults |
|--------|----------------|
| `{"do": "add_score", "value": 5}` | adds to `var` ("score"); `value` 1 |
| `{"do": "set_var", "name": "door", "value": "open"}` | sets a variable |
| `{"do": "add_var", "name": "keys", "value": -1}` | adds to a variable; `value` 1 |
| `{"do": "win", "message": "Escaped"}` | ends the game; `message` is the end screen's heading |
| `{"do": "lose", "message": "Caught"}` | the same, lost |
| `{"do": "respawn", "target": "player"}` | back to the last checkpoint or start; costs no life; health at zero is refilled |
| `{"do": "teleport", "target": "player", "to": "Roof"}` | moves it to rest at an entity, facing as that does, or at `[x, y, z]` |
| `{"do": "message", "text": "Go!", "seconds": 2}` | a line at the top; `seconds` 3; a new one replaces it |
| `{"do": "play_sound", "name": "win"}` | a sound from the list above; `volume` 1, `rate` 1 (pitch) |
| `{"do": "set_active", "target": "Wall", "active": false}` | hides and stops it, with every entity under it; `active` true brings back what was not off by itself |
| `{"do": "destroy", "target": "Wall"}` | removes it for good, with every entity under it |
| `{"do": "spawn", "source": "Crate", "at": "Drop"}` | adds a copy of an entity and every entity under it, switched on, at an entity or `[x, y, z]`; without `at`, where the source is |
| `{"do": "emit", "event": "alarm", "data": {"level": 2}}` | tells the scripts: `game.on('alarm', ...)` |
| `{"do": "restart"}` | starts the game again |
| `{"do": "set_camera", "mode": "top_down", "distance": 30}` | changes the view until the next change; topic `camera` |

`add_score` writes `score` even when `rules.var` names another variable: give it
that `var`. For copies, keep the source out of play with `"active": false`.
A copy is called `Crate#1`, `Crate#2`..., and what is under it
`<copy id>/<child id>`: `Saw#1/Teeth`.

### target

| `target` | Is |
|----------|----|
| left out, or `"other"` | who set it off: the visitor of a volume, what did the damage in `on_zero`; the player in `on_win` and `on_lose`. Only a `respawn` without `target` in `on_zero` is for the one at zero |
| `"self"` | the entity that has the list |
| `"parent"` | the nearest entity above that one: in a copied saw, its teeth's own saw, where `"Saw"` is the original |
| `"player"` | the player |
| any other text | the entity of that name; `validate_game` reports one that does not exist |

Always give `destroy` and `set_active` a `target`: without one they work on the
visitor, which is usually the player.
