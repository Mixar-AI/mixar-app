<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# authoring: set the game up

Every function returns `ok`, and `error` when it is `false`. Objects are given by
their Blender name. Positions are Blender metres, angles degrees.

## setup_vehicle

`setup_vehicle(object, wheels=None, front="-Y", preset="sport", tune=None, player=True)`

```python
setup_vehicle("Car", front="-Y", preset="rally", tune={"torque": 500})
```

Give the car's root object. It measures the model and finds the wheels:

| `method` in the result | What happened |
|------------------------|---------------|
| `given` | you named them: `wheels={"fl": "Tyre.001", "fr": ..., "rl": ..., "rr": ...}` |
| `children` | four wheel objects were found under the car, by name or by shape |
| `attached` | they were loose beside the car and are now its children |
| `split` | wheels that were part of the body's mesh were cut out into objects |
| `virtual` | none were found: the car drives, but no visible wheel turns |

A tyre with its rim and hub beside it is one wheel: they are hung on the tyre.
With more or fewer than four wheels (a lorry, a bike, a three-wheeler) `wheels` is
null in the result and the engine turns every wheel it finds by name; a warning
says which objects to rename if it could not.

- `front`: the way the nose points **in the model's own space**: `-Y`, `+Y`, `+X`
  or `-X`. Look at the model first. A wrong one drives backwards or sideways.
- `preset`: `sport`, `rally` (slides), `truck` (heavy, slow), `kart` (small),
  `arcade` (easiest: grips and stays upright).
- `tune` overrides the preset: `mass` kg, `torque` Nm, `gripScale` 1,
  `brakeTorque`, `lock` (steering, radians), `comHeight` m, `stability` and
  `airLevel` 0 to 1, `downforce`. Power and brakes are fitted to the wheel size.
- `player=False` makes a car that a script drives.
- Read `wheel_count`, `wheel_radius`, `wheelbase`, `track` and `size` (the whole
  car, `height` from the ground to its roof): a wheelbase of 0.03 means the model
  is not at real size. Scale it and run this again.

Run it again after changing the model. Never put a `body` on a vehicle.

## setup_character

`setup_character(object, player=True, **options)`

```python
setup_character("Hero", speed=4, run_speed=7, jump_height=1.5)
```

Give the model's root (its armature, for a rigged one). It fits a capsule, moves
the origin to the feet, applies the object's scale, and matches animation clips
named like `idle`, `walk`, `run`, `jump` and `fall`. Options are the props of
`character` below.

## setup_world

`setup_world(objects=None)`

```python
setup_world()            # every visible mesh that is not part of an entity yet
setup_world(["Bridge"])  # only these
```

Gives scenery a `static` body and picks the collider. `skipped` lists what stays
soft, such as clouds and grass, and why. Run it after the player is set up, and
again after adding scenery.

## add_marker

`add_marker(kind, name, location, size=None, rotation=None, **props)`

```python
add_marker("spawn", "Start", [0, 0, 0.3], rotation=90)
add_marker("checkpoint", "Gate_1", [40, -10, 2.5], size=[12, 2, 5], rotation=90)
add_marker("trigger", "Boost", [0, -30, 1], on_enter=[{"do": "message", "text": "Go!"}])
add_marker("hazard", "Lava", [0, -50, 0], size=[20, 20, 1], damage="respawn")
```

An invisible box in the level, `size` metres across X, Y and Z, centred on
`location`. The same name and kind moves the marker that is there. A name that
anything else has is left alone, and the new marker gets a number. Parent it to
an object (`marker.parent = car`) and it moves with it, and goes when it goes.

| Kind | Default size | Does |
|------|--------------|------|
| `spawn` | | where the player starts; unrotated it faces -Y, `rotation=90` faces +X |
| `checkpoint` | 12, 2, 5 | numbered by itself (`index` 0, 1, 2...); 0 is the start and finish line |
| `goal` | 12, 2, 5 | wins the game |
| `trigger` | 4, 4, 3 | runs `on_enter` and `on_exit` |
| `hazard` | 4, 4, 1 | takes `damage` from `health`, or sends the player back |
| `collectible` | 0.6 | a gold ball; for your own model use `set_entities` on it |

A volume may be flat: the engine makes every one at least 0.2 m thick.
A gate is wide in X and thin in Y, so it stands across a road along Y. Turn it by
90 for a road along X.

## set_entities

`set_entities([{ object, components, tags, active, replace }])`

```python
set_entities([
    {"object": "Crate", "components": {"body": {"type": "dynamic", "mass": 40}}},
    {"object": "Gem", "components": {"collectible": {"value": 5, "on_collect": [{"do": "message", "text": "Gem!"}]}}},
    {"object": "Lift", "components": {"body": {}, "mover": {"to": [0, 4, 0], "speed": 1.5, "pause": 1}}},
    {"object": "Sign", "components": None},
])
```

- Props merge into what is there. A null prop goes back to its default, a null
  component is removed, `"components": null` clears the object, `"replace": true`
  starts afresh.
- It is all or nothing: one bad item and nothing is written.
- Vectors in components are engine space, **Y up**: this lift rises 4 m.
- `"active": false` keeps the object out of the game until `set_active`, or as
  the source for `spawn`.
- Components cover the object and everything under it: use the root of a model.
- `trigger`, `checkpoint`, `goal` or `hazard` on an Empty of your own is as large as
  the Empty is drawn: a ball for the display type Sphere, a box for every other.
- An object hidden in Blender is not in the game. To have it appear later, show it
  and set `"active": false`.

## Components

| Component | Props and defaults |
|-----------|--------------------|
| `body` | `type` static, dynamic or kinematic; `collider` auto, box, sphere, capsule, cylinder, hull, mesh or none; `mass` kg; `friction` 0.7; `restitution` 0.1 (bounce); `lock_rotation` false; `gravity_scale` 1; `sensor` false; `surface` "tarmac" |
| `collectible` | `value` 1, `var` "score", `spin` 1.5, `bob` 0.15, `sound` "pickup", `respawn` 0 s (never), `on_collect` |
| `trigger` | `on_enter`, `on_exit`, `once` false, `filter` "player" (a tag, an entity or "any") |
| `goal` | `on_reach` `[{"do": "win"}]`, `filter` "player" |
| `checkpoint` | `index`, `filter` "player" |
| `spawn` | `for` "player" |
| `hazard` | `damage` 1 or "respawn", `on_hit`, `filter` "" (everybody) |
| `health` | `max` 3, `var` "health", `on_zero` `[{"do": "lose"}]` |
| `mover` | `to` (an offset) or `path` (offsets), `speed` 2 m/s, `mode` pingpong, loop or once, `pause` 0 s |
| `spinner` | `axis` [0, 1, 0], `speed` 1 rad/s |
| `animation` | `clip` (an action's name), `loop` true, `autoplay` true, `speed` 1 |
| `sound` | `name` (a built-in sound, below), `loop` false, `volume` 1, `autoplay` false, `spatial` false |
| `character` | `height`, `radius`, `speed` 4, `run_speed` 7, `jump_height` 1.2 m, `air_control` 0.3, `step_height` 0.35, `slope_limit` 50, `animations` |
| `vehicle` | written by `setup_vehicle`; change `preset`, `tune`, `auto_flip` true (rights itself) or `shell` here: the collision body is a "car" with a cabin or a "box" for a van or a bus |
| `script` | `files` `[{"src": "door", "props": {}}]` |

A `static` body does not move and may be any shape. A `dynamic` one falls and is
pushed; it is a box, ball or hull, never an exact `mesh`. Give props pushed by a
car a real `mass`. A prop of the wrong type is refused, and a `mover` needs `to`
or `path`. Topics `gameplay` and `physics` have the details.

## Actions

Lists such as `on_enter` hold actions, run in order: `{"do": name, ...}`.

| Action | Fields |
|--------|--------|
| `add_score` | `value`, `var` |
| `set_var`, `add_var` | `name`, `value` |
| `win`, `lose` | `message` |
| `message` | `text`, `seconds` |
| `teleport` | `target`, `to`: a marker's name, or a position |
| `respawn` | `target` |
| `set_active` | `target`, `active` |
| `spawn` | `source`, `at`: a marker's name, or a position |
| `destroy` | `target` |
| `play_sound` | `name`, `volume` 1, `rate` 1 (0.5 to 2, the pitch) |
| `set_camera` | `mode`, `distance`, `height` |
| `emit` | `event`, `data`: for scripts |
| `restart` | |

The sounds are the engine's own, for `sound`, `play_sound` and `collectible`:
`pickup`, `checkpoint`, `win`, `lose`, `click`, `countdown`, `go`, `hit`, `thud`,
`crash`. A game cannot ship a sound or picture file.

`target` is an entity's name, `"player"`, `"self"` (the entity with the list),
`"parent"` (the entity above that one) or `"other"` (who touched it, the default).
In `health.on_zero` a bare `{"do": "respawn"}` is for the entity at zero.
Prefer a marker's name to a position. `spawn` copies `source` and everything under it.

## configure_game

`configure_game(patch)` merges into the document; `null` deletes a key. Topic
`manifest` has every field.

```python
configure_game({"title": "Rooftops", "rules": {"lives": 3, "fall_y": -10}, "camera": {"distance": 8}})
```

`"player"` is the one entity that is driven or walks. Left out it is found by itself.
`{"player": false}` says there is none, for a shooting gallery, a point-and-click or a
puzzle board: then neither `setup_vehicle` nor `setup_character` is needed, and
`validate_game` names what cannot work without one. `null` makes it automatic again;
`setup_vehicle` and `setup_character` make their object the player.

## Scripts, checking, building

- `write_script(name, source)`: `name` is lower case letters, digits and `_`. The
  result's `next` says how to attach it. `read_script`, `delete_script`,
  `list_scripts` do what they say. Topic `scripting`.
- `validate_game()` -> `{ready, errors, warnings}`. An error stops the build.
- `build_game()` -> `{build_id, player, files, bytes, entities, warnings}`. After a
  failed build the last good one stays.
- `game_status()`: the document, the `player` (its name, `false` for a game without
  one, `null` when it is missing), entities, validation, and whether the build is
  `stale` (the scene changed since).
- `export_game_zip()` puts a zip in the user's Downloads that plays from any web host.
