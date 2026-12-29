<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# playtest: play the game and read what happened

`start_playtest(steps)` builds the game if the scene changed, opens it in a
hidden browser, presses the controls you list and returns facts. It runs much
faster than real time: 10 seconds of play take about a second.

"Changed" is anything the game would show: objects added, deleted, moved, shown
or hidden, meshes, materials, images, lights, cameras, markers, animation, the
game's own data. Three edits can go unnoticed, so call `build_game()` yourself
after them: more painting on an image that was already unsaved; UVs, colours,
faces or shape keys changed in a level of more than 500,000 vertices; a few
weights painted when its rigs have more than 20,000 in all.

```json
[ { "set": { "throttle": 1 }, "seconds": 3 },
  { "set": { "steer": 1 }, "seconds": 2 },
  { "set": { "throttle": null, "steer": null, "brake": 1 }, "seconds": 2 } ]
```

It answers `{ playtest_id }` at once. Ask `playtest_status(playtest_id)` until
`status` is `done` or `failed`. `done` means the game was played, **not** that it
is good: read `result`.

Always playtest after a build that changes how the game plays, and again after
each fix. Never tell the user a game works from a build alone.

## Steps

- `set` presses controls; `seconds` is how long the step lasts in game time.
- **A control stays pressed in later steps** until you set another value or
  `null`. In the example the car still accelerates while it steers.
- `aim` points: at an entity by name, which is followed while it and the view move,
  or at a place in the picture, `[x, y]`, x right and y up, -1 to 1. It stays like a
  control does; `null` lets go. It works with `set` in the same step.
- At most 40 steps, 60 s each, 120 s in all. `[]` only loads the game and runs
  it for a second.
- Every playtest starts a fresh game and goes past the title screen. A race
  countdown is sat out before the first step.
- The steps end early when the game is won or lost.

| Control | Value | |
|---------|-------|--|
| `throttle`, `brake` | 0 to 1 | `brake` reverses a car that has stopped |
| `steer` | -1 to 1 | **+1 is left**, -1 is right |
| `move_y`, `move_x` | -1 to 1 | a character: forward is +1, right is +1 |
| `look_x`, `look_y` | -1 to 1 | turn the camera |
| `handbrake`, `jump`, `run`, `interact`, `fire`, `reset`, `camera` | 0 or 1 | |

A character moves as the camera sees it, and the camera follows, so `move_x`
alone walks a curve. An action from the game's own `input` section works too.

To shoot at a target and then at another, let go of `fire` in between:

```json
[ { "aim": "Duck_1", "set": { "fire": 1 }, "seconds": 0.2 },
  { "aim": "Duck_2", "set": { "fire": 0 }, "seconds": 0.5 },
  { "set": { "fire": 1 }, "seconds": 0.2 } ]
```

Options: `capture` is `true` (one picture at the end), `"steps"` (one after each
step) or `false`. Leave `browser` at `"auto"`.

Steps worth having:

| To check | Steps |
|----------|-------|
| A car drives, turns, stops | the example above |
| Reverse | `[{"set":{"brake":1},"seconds":3}]` |
| A character walks and jumps | `[{"set":{"move_y":1},"seconds":2},{"set":{"jump":1},"seconds":0.2},{"set":{"jump":0},"seconds":2}]`; expect `up in the air` |
| Nothing falls or explodes by itself | `[{"set":{},"seconds":5}]` |
| The game can be won | steer along the route to the goal; expect `state: won` |

## Read `result.summary` first

A healthy drive:

```text
Car moved 51.8 m forward, from [0.0, 0.8, 0.0] to [17.2, 0.7, 48.9], top speed 81 km/h, 81 km/h at the end
Car is upright
state: playing
vars: score 0 -> 10
collected: 1
no errors
```

Good signs after 3 s of full throttle on flat ground: 30 to 40 m forward at 75 to
100 km/h (a `truck`: about 18 m, 40 km/h), upright, no errors. A character with
the default speeds covers up to 4 m each second, 7 m with `run`, and on flat
ground its height ends where it began.

Positions are where things are in the world, also for what hangs from another
entity. They are glTF space, in metres: `[x, up, z]`, which is Blender's
`(x, y, z)` as `[x, z, -y]`. A car whose front is Blender's -Y drives toward +z,
and its left is +x.

The rest of `result`:

| Field | Holds |
|-------|-------|
| `errors` | `[{ message, where, stack }]`; `where` names the entity and component |
| `events` | what happened, with the time `t`: `state`, `collected`, `checkpoint`, `lap`, `respawn`, `message`, the ten hardest `collision`s, and `trigger_enter` and `trigger_exit` of the player, 24 at most, with the volume as their entity |
| `moved` | every entity that changed place, and how far |
| `samples` | the player's position, speed and the vars over time; look here for *when* it went wrong |
| `aims` | for each step with an `aim`: `{ t, aim, x, y, visible, under }`; `under` is the entity that was there |
| `final` | the last snapshot: `entities` (position, components), `systems`; there `input.pointer` and `camera.pick`, the last thing a script picked |
| `stopped` | `completed`, `won`, `lost`, or `too_slow` |
| `frames` | names for `playtest_frame(playtest_id, name)` |
| `warnings` | steps or files that did not fit the game |

## When to look at a picture

Facts first: they are exact and cheap. Look at a frame when the question is how
it looks (camera framing, sky, missing textures, wheels in the wrong place, a
model facing the wrong way), and once before you call the game finished. The
picture shows the 3D view only, not the HUD, text or menus.

## From a bad result to a fix

Fix the first error first: one broken script or setting often causes the rest.
Change one thing, then run the **same** steps again and compare.

**`Car did not move`, or moved a metre and stands at 0 km/h**

1. `errors` names the car: fix that.
2. `state` is not `playing`: the game ended or paused. See `events`.
3. The steps had no `throttle`, or the car is not the player (`controls: "none"`,
   or another entity is tagged `player`).
4. `hardest collision` is large and it stopped at once: something solid is in
   the way. The `events` name it as `other`. Move it, or give it no body.
5. A huge impulse (tens of thousands) at the very start: the car begins *inside*
   something. Move the car or that object.
6. `never touched the ground`: see the next case.

**`went N m below where it started`, `never touched the ground`, `respawns: 1`**

The ground is not solid. It needs a `body` with `"type": "static"`:
`setup_world()` gives one to every visible mesh that has none. If the ground has
a body, the player starts beside or under it: raise the start point a little, or
move it over the ground.

**`is upside down` or `is tilted 85 degrees`**

Find when in `samples` and what it hit in `events`. In a corner: lower the centre
of mass with `tune.comHeight` (metres; 0.4 is low), or use the `arcade` preset.
After a jump: do not steer in the air, make the ramp lower, or raise
`tune.airLevel` (0 to 1). At the start: the ground under it is not flat, or it
spawns in contact with something.

**`moved N m backward` under throttle, or sideways**

The front is wrong. Run `setup_vehicle` again with the side of the model that is
its front (`"-Y"`, `"+Y"`, `"+X"`, `"-X"`). If only the steering is reversed,
check your sign: `steer: 1` is left.

**It spins or slides too much, or feels slow**

`tune.stability` nearer 1 and `tune.gripScale` above 1 hold it; `tune.torque`
makes it quicker. The `arcade` preset does all three.

**`position stopped being a number`**

The simulation broke: a zero size or mass, or a script dividing by zero.

**`1 error; first: sped is not defined (in Coin_1.script(script_door.js).update)`**

That script stopped at its first error; the rest of the game went on. Read the
name and line in `stack`, correct it with `write_script`, then playtest again.
`Unexpected token` in `init` means the file is not valid JavaScript at all.

**Nothing was `collected`, no `checkpoint`, never `won`**

Compare the path in `samples` with the object's position. If the player went
through it and there is still no event, the entity lacks the component, or its
`filter` does not match the player's tags. If it passed beside it, steer better
or move the object: a miss in your steps is not a fault in the game.

**A shot does not score**

The summary says what was in the way: `Crate was in front of Duck_1`, `Duck_1 was
out of the picture`. `last pick: nothing` with the aim on the target: the script
picks with a `tag` the target does not have. No `last pick` at all: no script
picked, so look at whether it reads `fire` with `pressed` in `fixedUpdate`, and
whether the step went from 0 to 1.

**`status: failed`**

`error` says which part did not work. "never finished loading" lists the page's
errors; "did not report in" means the page could not start and names a missing
file or a syntax error. "No Chrome, Edge, Chromium or Brave was found" means
there is no browser to hide: with the app open the user's preview tab is used.
Do not repeat a failed playtest unchanged more than once.

**`stopped: too_slow`**

The scene is too heavy to simulate. Use simpler colliders (`box` or `hull`
instead of `mesh`) and fewer dynamic bodies.
