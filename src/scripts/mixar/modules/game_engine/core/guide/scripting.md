<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# scripting: game scripts

Write a script only for what components, actions and rules cannot do. A script
is one ES module, saved with `write_script(name, source)` and built as
`script_<name>.js`. There are two kinds.

| Kind | Default export | Runs |
|------|----------------|------|
| Entity script | `class ... extends Behaviour` | on each entity whose `script` component lists it |
| Global script | `(game) => { ... }`, may be async | once per game, before any entity exists |

Attach an entity script with `set_entities`; `src` is the script's name:

```json
{ "object": "Door", "components": { "script": { "files": [
  { "src": "door", "props": { "height": 3 } } ] } } }
```

A script that no entity uses and that exports a function is a global script.

## Rules

- `import` only from `mixar`, at the top. three.js is its `THREE` export.
- No `eval`, `new Function`, `import()`, `require`, network requests or files
  from another host: the page's policy blocks them.
- No DOM. Show things with `game.emit('message', { text, seconds })`, `game.vars`
  and `game.ui`.
- Units are metres, seconds, radians and kilograms. The world is glTF space:
  **Y is up**. Blender's `(x, y, z)` is `(x, z, -y)` here.
- Read time from `game.time` or `dt`, never from `Date` or `setTimeout`: a
  playtest runs faster than real time.
- Keep state on `this` or in `game.vars`. A restart runs the file again, so a
  variable at the top of the file starts over; entities that use the same file
  share it within a run.
- `game.ui`, `game.audio`, `game.camera` and `game.render` are null in a game
  with no screen. Write `game.audio?.play('pickup')`.
- An error in a hook is logged once in the playtest's `errors` and switches
  that script off. The rest of the game goes on.

## An entity script

```js
import { Behaviour, THREE } from 'mixar';

export default class Example extends Behaviour {
	static defaults = { speed: 2 };   // props the entity may leave out
	init() {}                         // once, every entity exists; may be async
	start() {}                        // once, when play starts
	fixedUpdate(dt) {}                // 120 times a second, before physics: input, forces, movement
	postPhysics(dt) {}                // after physics: read where things ended up
	update(dt) {}                     // each drawn frame: looks only
	lateUpdate(dt) {}                 // each drawn frame, after every update
	onCollision({ other, impulse, point, normal }) {}   // touched something solid
	onTriggerEnter({ other, trigger }) {}   // something entered this sensor, or this entered one
	onTriggerExit({ other, trigger }) {}
	snapshot() { return null; }       // small JSON a playtest should see
	dispose() {}                      // stop what init started
}
```

On `this`: `entity`, `game`, `props`, `object3d` (the three.js object), `input`,
`physics`. Put game logic in `fixedUpdate`: it runs in even steps whatever the
frame rate, so a slow computer plays the same game.

## The entity

- `id` (the Blender object's name), `tags`, `hasTag(tag)`, `active`, `destroyed`.
- `position`, `quaternion`: the object's own, relative to its parent.
- `get(type)`, `has(type)`: a component, such as `entity.get('vehicle').speed`.
- `setActive(bool)` hides it and stops it; `destroy()` removes it for good.
- `on(name, fn)`: this entity's events. Returns a function that stops listening.

## The game

- Find: `game.player`, `game.find(id)`, `game.findByTag(tag)`,
  `game.entityOf(object3d)`.
- Values: `game.vars.get(name, fallback)`, `set(name, value)`,
  `add(name, amount)`. The HUD and playtests read them.
- Time: `game.time.elapsed` (seconds of play), `game.time.scale` (0.5 is slow motion).
- Spawn: `game.spawn(sourceId, { id, position: [x, y, z], rotation: [x, y, z, w] })`
  copies an entity with its components, and every entity under it: a copy's child is
  `game.find(copy.id + '/Teeth')`. A copy of a switched-off entity is switched off
  too: call `copy.setActive(true)`. Never spawn without bound: destroy what is done
  with. A game holds 3000 entities; past that nothing is made and one error is logged.
  `game.createEntity({ id, primitive, transform, components })` makes a new one.
- Remove: `entity.destroy()`.
- End: `game.win({ message })`, `game.lose({ message })`, `game.restart()`.
- Actions: `game.runActions([{ do: 'add_score', value: 5 }], { entity, other })`.
- Events: `game.on(name, fn)`, `game.once`, `game.emit(name, payload)`. Call the
  function `on` returns in `dispose`.

| Event | Payload |
|-------|---------|
| `start`, `state` | `{}`, `{ state, from }` |
| `var_changed` | `{ name, value, previous }` |
| `collision` | `{ entity, other, impulse }` |
| `trigger_enter`, `trigger_exit` | `{ entity, other }`: `entity` owns the sensor |
| `collected`, `checkpoint`, `lap` | `{ entity, by }`, `{ entity, index, lap }`, `{ lap, time, best }` |
| `respawn`, `entity_created`, `entity_destroyed` | `{ entity }` |
| `message` | `{ text, seconds }`: emit it to show text |

## Input

`input.axis(name)` is a number, `input.down(name)` a bool; `input.pressed(name)`
and `input.released(name)` are true for one fixed step.

Axes: `throttle`, `brake` (0..1), `steer` (**left is positive**), `move_x`,
`move_y`, `look_x`, `look_y`. Buttons: `handbrake`, `jump`, `run`, `interact`
(E), `fire` (J, left mouse), `reset` (R), `camera` (C), `pause`.

New action: `input.bind('horn', { keys: ['KeyH'] })`. Drive one from code, as an
AI would: `input.setVirtual('throttle', 1)`, then `null` to let go.

`input.pointer` is `{ x, y, inside }`, where the mouse is: x right, y up, -1 to 1.
`input.setPointer(x, y)` moves it, `null` lets go. To aim with it: topic `input`.

## Physics

Vectors are `[x, y, z]` or a `THREE.Vector3`.

- `physics.raycast(origin, direction, maxDistance, { exclude, sensors })` returns
  `{ entity, point, normal, distance }` or null. Exclude the entity that asks.
- `physics.velocityOf(entity)`, `setVelocity(entity, v)`,
  `applyImpulse(entity, v)` (N·s, dynamic bodies only).
- `physics.teleport(entity, position, quaternion)` moves something at once.
- To move a platform or a door, change `entity.position` in `fixedUpdate`: a
  static body that moves carries and pushes what it touches. Never do that to a
  dynamic body, a vehicle or a character.

## Screen, sound and view

Each is null in a game with no screen, so call them with `?.`.

- `game.ui.setHud(key, value)`: `setHud('Fuel', 40)` shows a line of your own,
  null removes it. The built-in keys (`speed`, `timer`, `score`...) turn a widget
  on or off.
- `game.ui.showScreen(name, { title, text, rows: [{ label, value }], buttons: [{ label, actions }] })`
  shows a screen of your own and pauses until a button closes it;
  `game.ui.hideScreen()` closes it.
- `game.audio.play(name, { volume, rate })`: `pickup`, `checkpoint`, `win`, `lose`,
  `click`, `countdown`, `go`, `hit`, `thud` or `crash`. These are all there are: a
  game has no sound files of its own. `rate` changes the pitch, 0.5 to 2.
- `game.camera.setMode(mode, { distance, height, target })` (modes: topic
  `camera`), `game.camera.shake(0.5)`: 0.2 is a bump, 1 a crash.
- `game.camera.pick({ tag, exclude, maxDistance })` is the entity under the pointer,
  `{ entity, point, distance }` or null; it needs no `body`. Give `x` and `y` for
  another place. `game.camera.ray(x, y)` is `{ origin, direction }`;
  `game.camera.project(entity)` is `{ x, y, visible }`. More: topic `camera`.

## Example 1: a door that opens for the player

```js
import { Behaviour, THREE } from 'mixar';

const here = new THREE.Vector3();
const there = new THREE.Vector3();

export default class Door extends Behaviour {
	static defaults = { height: 3, speed: 2, reach: 4 };
	init() {
		this.closed = this.entity.position.y;
		this.open = false;
	}
	fixedUpdate(dt) {
		const { player } = this.game;
		if (!player) return;
		// From where the door stands when shut, or it would move out of reach as it opens.
		this.object3d.getWorldPosition(here).y += this.closed - this.entity.position.y;
		const near = here.distanceTo(player.object3d.getWorldPosition(there)) < this.props.reach;
		if (near && this.input.pressed('interact')) this.open = !this.open;
		const goal = this.closed + (this.open ? this.props.height : 0);
		const step = this.props.speed * dt;
		this.entity.position.y += THREE.MathUtils.clamp(goal - this.entity.position.y, -step, step);
	}
	snapshot() {
		return { open: this.open };
	}
}
```

## Example 2: a guard that chases what it can see

The entity needs a `body` with `type: "dynamic"` and `lock_rotation: true`.

```js
import { Behaviour, THREE } from 'mixar';

const from = new THREE.Vector3();
const way = new THREE.Vector3();

export default class Guard extends Behaviour {
	static defaults = { speed: 3, sight: 15 };
	fixedUpdate() {
		const { player } = this.game;
		if (!player) return;
		this.object3d.getWorldPosition(from);
		player.object3d.getWorldPosition(way).sub(from);
		const hit = this.physics.raycast(from, way, this.props.sight, { exclude: this.entity });
		this.sees = !!hit && hit.entity === player;
		const fall = this.physics.velocityOf(this.entity).y;
		way.setY(0).setLength(this.sees ? this.props.speed : 0);
		this.physics.setVelocity(this.entity, [way.x, fall, way.z]);
	}
	onCollision({ other }) {
		if (other === this.game.player) this.game.lose({ message: 'Caught!' });
	}
	snapshot() {
		return { sees: this.sees };
	}
}
```

## Example 3: a global script with an action, a component and waves

`Crate` is an entity in the scene that is switched off. Any action list may now
use `{ "do": "drop_crate", "at": [0, 8, 0] }`, and any entity `"pulse": {}`.

```js
import { Component, registerAction, registerComponent } from 'mixar';

registerAction('drop_crate', (game, { at = [0, 8, 0] }) => {
	const crate = game.spawn('Crate', { position: at });
	if (crate) crate.setActive(true);
});

registerComponent(class Pulse extends Component {
	static type = 'pulse';
	static defaults = { amount: 0.1, rate: 4 };
	update() {
		const wave = Math.sin(this.game.time.elapsed * this.props.rate);
		this.entity.object3d.scale.setScalar(1 + wave * this.props.amount);
	}
});

export default (game) => {
	game.on('collected', () => {
		const taken = game.vars.add('taken', 1);
		if (taken % 3 !== 0) return;
		game.emit('message', { text: `Wave ${taken / 3}`, seconds: 2 });
		game.runActions([{ do: 'drop_crate', at: [taken, 8, 0] }]);
	});
};
```

## Example 4: a shooting gallery

A `System` is one object for the whole game: a script's `start`, `fixedUpdate`,
`update` and `snapshot`, with no entity. The targets need the tag `target` and no
`body`; the game needs `"input": {"pointer": "aim"}` and a `fixed` camera.

```js
import { System, registerSystem } from 'mixar';

class Gallery extends System {
	static id = 'gallery';
	down = [];   // what was hit, and when it comes back
	fixedUpdate() {
		const { game } = this;
		const now = game.time.elapsed;
		for (const { target, at } of this.down) if (at <= now) target.setActive(true);
		this.down = this.down.filter(({ at }) => at > now);
		if (!game.input.pressed('fire')) return;
		game.vars.add('shots', 1);
		const hit = game.camera?.pick({ tag: 'target' });
		if (!hit) return;
		game.runActions([{ do: 'add_score', value: 10 }], { entity: hit.entity });
		game.audio?.play('hit');
		hit.entity.setActive(false);
		this.down.push({ target: hit.entity, at: now + 3 });
	}
}

export default () => registerSystem(Gallery);
```
