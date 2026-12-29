<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# character: somebody on foot

Use `setup_character` (topic `authoring`): it fits the capsule, puts the origin at
the feet and finds the clips. Options are the props below.

```python
setup_character("Hero", speed=4, run_speed=7, jump_height=1.5)
```

An upright capsule walks, runs, jumps, climbs steps and slopes, slides along
walls, rides platforms and pushes loose things. The model is moved with it. It
makes its own rigid body: never give it, or a part of it, a solid `body`.

## Props and defaults

| Prop | Default | |
|------|---------|--|
| `controls` | `"player"` | `"none"`: a script walks it |
| `height`, `radius` | `1.8`, `0.35` | m, the capsule. The narrowest gap it fits is a little over twice `radius` |
| `speed` | `4` | m/s, a game's walk: a real brisk one is 2, a jog 3 |
| `run_speed` | `7` | m/s with `run` held; the same as `speed` for no running |
| `jump_height` | `1.2` | m the feet rise; `0` for no jumping |
| `air_control` | `0.3` | 0 to 1, how much it steers in the air |
| `turn_speed` | `10` | how quickly it turns to face its way: higher is quicker |
| `step_height` | `0.35` | m, the highest step it walks up |
| `slope_limit` | `50` | degrees; it slides off anything steeper |
| `animations` | `{}` | `{ "idle": "Name", ... }`, below |

Fit the level to these: stairs up to `step_height`, a ledge to jump onto up to
about 0.1 m under `jump_height`. A running jump at the defaults covers 6.9 m on the
flat, so a gap of 5 m is fair. Change `gravity` and `jump_height` stays true, but
the time in the air does not.

## How it moves

- W A S D, the arrows or the left stick; Shift runs, Space jumps. Forward is where the camera
  looks, and the character turns to face the way it goes.
- It is up to speed in about 0.2 s. A jump still counts 0.1 s after walking off an
  edge and 0.12 s before landing.
- Feet stay on the ground over steps and down slopes. Walking off a drop higher
  than `step_height` is a fall.
- It will not go under a roof lower than `height`.
- It stands on `static`, `kinematic` and `dynamic` bodies, and goes along with a
  moving platform, lift or turntable.
- It weighs 70 kg to what it pushes: in 3 s a 20 kg crate goes 3 m, a 200 kg one
  1.7 m, a 1 tonne one 0.5 m. To stop it being pushed, make a thing `static`.
- It cannot climb, swim or crouch. Do those in a script.

## Clips

States: `idle`, `walk`, `run`, `jump`, `fall`. For each, the clip named in
`animations`, else one with that word in its name, whatever its case
(`Armature|Walk`). `setup_character` fills `animations` when names match.

```json
{"object": "Hero", "components": {"character": {"animations": {"idle": "Breathing", "run": "Sprint"}}}}
```

- One clip fades into the next in 0.2 s. `walk` and `run` play faster or slower with
  its speed.
- With no `run` clip it plays `walk`, and the other way round; `jump` and `fall`
  stand in for each other. With no `idle` it goes to its rest pose.
- A walk that travels is held in place.
- A wrong name is a warning that lists the clips there are. No clips at all is fine.
- Each clip has to be an action on the character's own rig: one that moves another
  object is not used.

## From a script

`const hero = entity.get('character')`:

- `hero.setInput({ move_x, move_y, jump, run })` walks it. Here `move_x` is **along
  the world's X and `move_y` along its Z**, whatever the camera does. It holds until
  the next call and wins over the player; `setInput(null)` lets go. `jump: true`
  held on jumps again at every landing. While a race counts down nobody walks,
  scripted or not: what is set then starts at "go".
- Read `speed` (m/s), `velocity`, `grounded`, `heading` (radians, 0 is +Z, left positive).
- `physics.setVelocity(entity, [0, 8, 0])` throws it: 8 m/s up is 3.3 m high.
  `applyImpulse` does nothing to it.
- `physics.teleport(entity, position)` puts it there, still.
- `collision` fires when it runs into something that can move, and when something
  hits it; walls and floors do not count. Sensors notice it, down to its feet.

A walker that follows the player, on an object set up with `player=False`:

```js
import { Behaviour } from 'mixar';

export default class Follower extends Behaviour {
	static defaults = { near: 2, far: 20 };
	fixedUpdate() {
		const { player } = this.game;
		const walker = this.entity.get('character');
		if (!player || !walker) return;
		const way = player.position.clone().sub(this.entity.position).setY(0);
		const distance = way.length();
		const going = distance > this.props.near && distance < this.props.far;
		if (going) way.normalize();
		walker.setInput({ move_x: going ? way.x : 0, move_y: going ? way.z : 0, run: distance > 8 });
	}
}
```

It walks straight there: it goes round nothing, though it slides along walls.

A playtest shows `grounded`, `speed` and `velocity`, and the engine's warnings as
lines that start with `Physics:`.

## When something is wrong

| Fault | Cause and cure |
|-------|----------------|
| falls through the world | the ground has no `body`: run `setup_world()` |
| does not move | `controls` is `none`, a race's countdown is running, or a script holds `setInput` |
| floats | something under its root reaches lower than its feet, such as a stand or a shadow plane: the lowest point is what stands on the ground |
| "the model is 3 m tall and its character 1.8 m" | the model was scaled since: run `setup_character` again |
| stops at stairs | a step is higher than `step_height`; or give the stairs `collider` `mesh` |
| stops at a doorway | the doorway's collider is a `hull` or `box`: use `mesh`. Or `radius` is too large |
| slides down a hill | steeper than `slope_limit` |
| slides about in one pose | no clip matched: read the warning, set `animations` |
| walks backwards in its clip | the model has to face Blender's -Y |
| moves through others | everything solid needs a `body`; people are `character`, not meshes |
