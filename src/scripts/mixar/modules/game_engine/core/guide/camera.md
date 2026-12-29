<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# camera: the player's view

**Leave it alone first.** With no `camera` settings the view follows the player,
fitted to its size, and keeps out of walls. Look at a playtest's picture, then
change what is wrong. Every `json` block here is a patch for `configure_game`.

```json
{"camera": {"distance": 9, "height": 3}}
```

| The player has | Automatic mode | C goes through |
|----------------|----------------|----------------|
| a `vehicle` | `chase` | `chase`, `first_person`, `top_down` |
| anything else | `third_person` | `third_person`, `first_person` |
| no player at all | `orbit` | |

## Which mode

| Mode | For |
|------|-----|
| `chase` | cars, and anything that goes where it points |
| `third_person` | a character; the mouse turns the view, and the character walks where it looks |
| `first_person` | shooters, horror, tight rooms; the driver's seat |
| `top_down` | mazes, puzzles, arcade driving, crowds |
| `fixed` | a single room or arena framed by a camera you placed in Blender |
| `orbit` | showing something off; slowly turns by itself |

## Settings for every mode

| Key | Default | |
|-----|---------|--|
| `mode` | automatic | one of the six |
| `target` | the player | an entity's name: what to follow |
| `fov` | 55; `first_person` 68; `fixed` the Blender camera's | vertical degrees, 5 to 150 |
| `distance`, `height` | fitted to the target | metres; what they measure depends on the mode |
| `modes` | the table above | the list C goes through; `[]` locks the view |
| `near`, `far` | 0.1, 4000 | metres; what is nearer or farther is not drawn |

- `distance` and `height` belong to the `mode` you name with them; the other views
  C reaches stay automatic. With no `mode` they apply to all of them.
- On a tall phone screen the `fov` widens by itself.
- Angles are degrees.

## chase

`distance` behind the middle of the target, `height` above its lowest point.
Automatic for a car 4.4 m long and 1.4 m high: 6.6 behind, 2.2 above.

```json
{"camera": {"mode": "chase", "distance": 7, "height": 2.5, "fov": 60}}
```

It swings round late in a corner, so a slide shows, and at speed moves back a
little and widens by up to 14 degrees. The player may look round; it comes back
behind once the car moves. For a kart, less `height`; for a truck, both larger.

## third_person

`distance` from the point it looks at, `height` of that point above the feet
(automatic: 86% of the character). A 1.8 m character gets 4.1 and 1.55. `pitch`
13.75 is how far down it looks at the start.

```json
{"camera": {"mode": "third_person", "distance": 3, "height": 1.6}}
```

With no mouse on the view it drifts back behind a character on the move.

## first_person

`height` is the eyes above the feet (automatic: 92% of the character), and the
character's own model is hidden. In a vehicle it sits over the bonnet, and
`height` is not used. `distance` never is.

```json
{"camera": {"mode": "first_person", "height": 1.7, "fov": 75, "modes": []}}
```

## top_down

`distance` is how far above the target it is (automatic: five times its length or
height, 12 to 60); `height` is not used. `tilt` 20 leans the view: near 0 is a
map, 60 a strategy game. `heading` 0 has Blender's +Y up the screen; 90 has -X.

```json
{"camera": {"mode": "top_down", "distance": 35, "tilt": 35}}
```

The map never turns with the player. A character still walks up the screen on W.

## fixed

`node` is the name of a visible camera, an object or a marker; without it the
scene's active camera is used. A plain Empty is not part of a game. `track` false
keeps it still; true turns it to watch the target.

```json
{"camera": {"mode": "fixed", "node": "Camera", "track": true}}
```

The view is what that camera sees in Blender, lens included. Without a camera in
the scene this is an error and an `orbit` is shown.

## orbit

Round the target, or the whole scene when there is no player. `distance`, `height`
and `pitch` are as in `third_person`, but it looks at the middle. `auto` 0.12 is
the radians a second it turns until the player drags the view, 0 for none.
`heading` is the way it looks at the start (automatic: as the target does): 0 is
Blender's -Y, 90 is +X. In a game that aims (`input.pointer`) `auto` is 0.

```json
{"camera": {"mode": "orbit", "distance": 12, "pitch": 25, "auto": 0.3}}
```

## Changing it during play

An action, in any list:

```json
{"rules": {"on_lose": [{"do": "set_camera", "mode": "top_down", "distance": 40}]}}
```

`set_camera` takes a `mode` and the settings of that mode, `target` too. The view
glides there; `"cut": true` jumps. It stays until the next change, so a trigger
that changes it in `on_enter` should change it back in `on_exit`:

```python
add_marker("trigger", "Cave", [20, -40, 2], size=[8, 8, 4],
           on_enter=[{"do": "set_camera", "mode": "top_down", "distance": 14}],
           on_exit=[{"do": "set_camera", "mode": "third_person"}])
```

In a script: `game.camera.setMode('fixed', { node: 'Camera.001', track: true })`,
`game.camera.target = 'Boss'` (null is the player again), `game.camera.shake(0.5)`
(0.2 a bump, 1 a crash; collisions shake it by themselves), and `game.camera.yaw`,
the way the game's view faces once settled, in radians: "forward" for controls.
A glide between views, the title's turn and a shake do not move it.

## What is under a point of the picture

For scripts, whatever the mode. A place in the picture is x right, y up, each -1 to
1 from edge to edge, `(0, 0)` the middle: the terms of `input.pointer`.

| Call | Answer |
|------|--------|
| `game.camera.pick({ x, y, maxDistance, tag, exclude })` | `{ entity, point, distance }` of the nearest entity drawn there, or null |
| `game.camera.ray(x, y)` | `{ origin, direction }`, the line from the eye through that place |
| `game.camera.project(entity)`, or a `THREE.Vector3` | `{ x, y, visible }`: where it is in the picture |

- `pick` and `ray` without a place use the player's pointer (topic `input`).
- `pick` looks at the meshes, not the physics: a target needs no `body`, and is hit
  where it is drawn, also while an `animation`, a `mover` or a script moves it.
- A mesh counts as the nearest entity above it. What is switched off or invisible
  is not there, and neither is scenery that is no entity.
- `tag` keeps only entities with that tag and `exclude` (an entity or a list) leaves
  some out: **the pick goes through all the others**. For a target that can hide,
  pick without a tag and look: `hit?.entity.hasTag('target')`. `setup_world` makes
  the scenery entities, so that it covers.
- `project` gives the middle of what is drawn of the entity, not its origin.
  `visible` is false out of the picture or switched off; it does not say that
  something stands in front. Behind the eye x and y still tell the side.
- `game.camera` is null in a game with no screen: `game.camera?.pick()`.

## When a picture looks wrong

| You see | Do |
|---------|----|
| the player very small or huge | check that the model is at real size, then `distance` |
| the ground fills the picture | less `height` in `chase`, less `pitch` in `third_person` |
| the back of the car hides the road | more `height` |
| the car drives towards the camera | the model faces the other way: `front` in `setup_vehicle` |
| a wall in front of the lens | walls push the camera in by themselves if they are solid: `setup_world` |
| far mountains cut off | a larger `far` |
| the title or the win screen turning round the player | meant; `fixed` stays still |
