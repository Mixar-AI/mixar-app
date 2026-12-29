<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# physics: bodies, sensors and what they tell you

`setup_world()` gives scenery its bodies; `setup_vehicle` and `setup_character`
make their own. You set a `body` yourself for things that fall, are pushed, or
only notice. Vectors here are engine space: metres, **Y up**.

```json
{"object": "Crate", "components": {"body": {"type": "dynamic", "mass": 40}}}
{"object": "Ball", "components": {"body": {"type": "dynamic", "collider": "sphere", "mass": 5, "restitution": 0.7}}}
{"object": "Fence", "components": {"body": {"collider": "box"}}}
```

Each line is one item for `set_entities([...])`.

## Which `type`

| `type` | Is | Moved by |
|--------|----|----------|
| `static` | ground, walls, buildings | nothing; if a mover, an animation or a script does move it, it becomes `kinematic` by itself |
| `kinematic` | doors, lifts, platforms | its object: carries what rests on it, pushes what is in the way, stops for nothing |
| `dynamic` | crates, balls, barrels | gravity, pushes and hits |

- Move a `dynamic` body with `applyImpulse` or `setVelocity`, not by its position.
- The body covers the object and every mesh under it, except children that are
  entities with components of their own.
- No `body` on an object with a `vehicle` or a `character`, and no solid one on a
  part of those or of a `dynamic` body: it is ignored with a warning. A `sensor` on
  a part is fine and rides along.

## Props and defaults

| Prop | Default | |
|------|---------|--|
| `type` | `"static"` | |
| `collider` | `"auto"` | the table below |
| `size`, `radius`, `height` | `null` | metres; left out, fitted to the mesh |
| `mass` | `null` | kg; left out, volume x `density` |
| `density` | `500` | kg per m³: a 1 m crate is 500 kg |
| `friction` | `0.7` | 0 is ice. Tyres do not use it, they use `surface` |
| `restitution` | `0.1` | bounce: 0 none, 1 all of it |
| `linear_damping`, `angular_damping` | `0`, `0.05` | how fast moving and turning die away |
| `gravity_scale` | `1` | 0 floats |
| `lock_rotation` | `false` | `true` keeps it upright: an enemy that slides about |
| `ccd` | `false` | `true` for small fast things, see below |
| `sensor` | `false` | `true` notices and blocks nothing |
| `surface` | `"tarmac"` | what tyres feel: topic `vehicle` |

**Give everything a player hits a `mass`.** At the default density a 2 m crate is
4 tonnes: it takes a car from 70 km/h to 14. At 100 kg it flies and the car goes on.

## Which `collider`

| `collider` | Shape | Cost of 200 falling, for `box` = 1 |
|------------|-------|------|
| `sphere` | a ball round the longest side | 0.5 |
| `capsule` | a rounded post along the longest side | 0.7 |
| `box` | the bounding box, turned with the object | 1 |
| `cylinder` | along the axis that suits it: a wheel lies down | 1.9 |
| `hull` | shrink-wrap: no dents or holes | 2.7 |
| `mesh` | every triangle, hollow; not for `dynamic`, which gets a `hull` | static only |
| `none` | nothing touches it | 0 |

- `auto`: `mesh` for static and kinematic, `hull` for dynamic, the exact shape for
  a `primitive`, a box for a sensor.
- A `mesh` costs loading time more than speed: 14 ms for 20,000 triangles and
  140 ms for 200,000, measured on a laptop. Rays cost the same on either.
- Use `mesh` for ground, ramps, arches, rooms: anything you go into or over. Use
  `box` or `hull` for the rest.
- A `hull` fills a doorway, a cup or a ring. If a player cannot get in, that is why.
- Both sides of a `mesh` are solid, so flipped normals do not matter. It is a
  skin, though: something fast and small can end up inside or through it.

**Tunnelling.** There are 120 steps a second. A 20 cm ball starts to pass a thin
`mesh` wall at 15 m/s and a 20 cm thick `box` at 30. `"ccd": true` stopped it at
every speed tried, up to 120 m/s. Cars have it on already.

## Sensors

`trigger`, `collectible`, `checkpoint`, `goal` and `hazard` make their own
sensor. Make one by hand only for a script:

```json
{"object": "Zone", "components": {"body": {"sensor": true}, "script": {"files": [{"src": "zone"}]}}}
```

- It fits a box to the mesh, 10 cm larger on every side. On an Empty it is the box
  the Empty draws. `size`, or `collider` with `radius` and `height`, sets it.
- It notices dynamic and kinematic bodies, cars and characters. Never static
  ones, nor other sensors.
- Parented to a car, a character or a crate it goes where that goes, and never reports
  it, nor anything else it sits under.
- What is inside at the start enters on the first step.
- Standing still in one is one enter, and no exit until it is 5 mm clear of it.
- It is at least 20 cm thick along each of its axes, grown evenly about its middle,
  so a pad drawn flat on the floor works. Still, let one rise 5 cm above the floor:
  where the ground is uneven, a flat one can end up too deep under it.
- So a flat one also reaches feet up to 12 cm above it: put stepping stones over a
  flat `hazard` higher than that.
- A car counts from its roof down to the road, so it picks up what passes between
  its wheels.

## Events

Heard by `game.on(...)`, `entity.on(...)` and a script's hooks.

| Event | When | Payload |
|-------|------|---------|
| `collision` | two solid bodies start to touch | `{ entity, other, impulse, point, normal }` |
| `trigger_enter`, `trigger_exit` | the first part goes in, the last comes out | `{ entity, other, trigger }` |

- Both sides hear a `collision`: `entity` is the one told, `normal` points at it
  from `other`.
- `impulse` is N·s, mass times change of speed. A walker into a 20 kg crate is
  about 60, a car into a wall at 50 km/h about 20,000. Use it to ignore scrapes.
- One pair reports again only after 0.15 s, unless the new hit is twice as hard.
- A `character` reports what it bumps into if that can move. Walls and floors
  report nothing for it.
- Tyres report nothing: only a car's body collides.
- Switched off or destroyed inside a sensor counts as leaving it.

## Asking and pushing, from a script

```js
import { Behaviour } from 'mixar';

export default class Bomb extends Behaviour {
	static defaults = { reach: 6, push: 300 };
	onTriggerEnter({ other }) {
		if (other !== this.game.player) return;
		const from = this.entity.position;
		for (const thing of this.game.findByTag('loose')) {
			const way = thing.position.clone().sub(from);
			const distance = way.length();
			if (distance > this.props.reach) continue;
			const hit = this.physics.raycast(from, way, distance, { exclude: this.entity });
			if (hit && hit.entity !== thing) continue;   // something stands between
			way.y += 1;
			this.physics.applyImpulse(thing, way.setLength(this.props.push));
		}
		this.entity.destroy();
	}
}
```

| `this.physics.` | |
|-----------------|--|
| `raycast(origin, direction, maxDistance, { exclude, sensors })` | the first solid thing: `{ entity, point, normal, distance }`, or null. `exclude` is an entity or a list. `direction` may be any length |
| `applyImpulse(entity, v, point)` | N·s, `dynamic` bodies and cars; `point` makes it spin. 300 moves 30 kg at 10 m/s |
| `setVelocity(entity, v)` | m/s; also throws a character or a car |
| `velocityOf(entity)` | m/s, for any body |
| `teleport(entity, position, quaternion)` | puts it there, stopped; cars and characters are lifted clear of the ground |

Leave the asker out of its own ray with `exclude`. A ray through a car misses the
gap under it.

## When something is wrong

| What you see | Cause and cure |
|--------------|----------------|
| falls through the ground | the ground has no `body`: run `setup_world()`. Or it is small and fast: `ccd` |
| hangs in the air, or will not go in | a `hull` or `box` round a shape with a hole: `"collider": "mesh"` |
| jumps apart at the start | two solid bodies overlap: move them apart |
| will not budge | `static` is the default: `"type": "dynamic"` |
| a crate stops a car dead | it has no `mass`, so it weighs what its size does |
| a door or lift goes through things | normal: `kinematic` stops for nothing |

A playtest shows `body` as `{ type, velocity, sleeping }`, and the engine's warnings
as lines that start with `Physics:`. Read those first.
