// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Volumes that sit under something else, with the real physics: they go where it goes, and off when it goes off.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { install as installCharacter } from '../../src/character/index.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { Behaviour } from '../../src/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { install as installRules } from '../../src/rules/index.js';
import { install as installVehicle } from '../../src/vehicle/index.js';
import { GROUND, LIMIT, near, play } from '../physics/helpers.mjs';
import { model } from '../vehicle/helpers.mjs';

const installs = [installPhysics, installCharacter, installVehicle, installRules, installGameplay];
const at = (x, y, z) => ({ transform: { position: [x, y, z] } });
const box = (name, size = [2, 1, 2]) => {
	const mesh = new THREE.Mesh(new THREE.BoxGeometry(...size), new THREE.MeshBasicMaterial());
	mesh.name = name;
	return mesh;
};
/** A box, pushed along by `slide`. */
const SLIDER = { id: 'Me', tags: ['player'], primitive: { shape: 'box', size: [1, 1, 1] }, ...at(0, 0.6, 0), components: { body: { type: 'dynamic', lock_rotation: true, friction: 0 } } };
const seconds = (game, count) => game.step(Math.round(count * 120));
/** Push the player along at 5 m/s: only something solid stops it. */
const slide = (game, count) => {
	for (let i = 0; i < Math.round(count * 120); i++) {
		game.physics.setVelocity(game.player, new THREE.Vector3(0, game.physics.velocityOf(game.player).y, 5));
		game.step(1);
	}
};
const world = (game, id) => game.find(id).object3d.getWorldPosition(new THREE.Vector3());
const sensorAt = (game, id) => new THREE.Vector3().copy(game.physics.records.get(game.find(id)).rigid.translation());
/** What happens to the player, as "name entity other". */
const listen = (game) => {
	const heard = [];
	for (const name of ['trigger_enter', 'trigger_exit', 'respawn', 'collected']) {
		game.on(name, ({ entity, other }) => [entity, other].includes(game.player) && heard.push([name, entity.id, other?.id].filter(Boolean).join(' ')));
	}
	return heard;
};

test('a switch takes away a saw and the teeth on it, and gives both back', LIMIT, async () => {
	const saw = { id: 'Saw', primitive: { shape: 'box', size: [4, 1, 0.4] }, ...at(0, 0.5, 8), components: { body: {}, mover: { to: [2, 0, 0], speed: 1 } } };
	const teeth = { id: 'Teeth', parent: 'Saw', components: { hazard: { size: [6, 2, 1], damage: 'respawn' } } };
	for (const does of ['set_active', 'destroy']) {
		const game = await play([GROUND, SLIDER, saw, teeth], { installs });
		const heard = listen(game);
		slide(game, 1.6);
		assert.deepEqual(heard.splice(0), ['respawn Me', 'trigger_enter Teeth Me', 'trigger_exit Teeth Me'], 'it bites');

		const bodies = game.physics.world.bodies.len();
		game.runActions([{ do: does, target: 'Saw', active: false }]);
		slide(game, 3);
		assert.ok(world(game, 'Me').z > 10, `${does}: past the saw, at ${world(game, 'Me').z}`);
		assert.deepEqual(heard, [], `${does}: nothing bites`);
		assert.equal(game.physics.world.bodies.len(), does === 'destroy' ? bodies - 2 : bodies);
		if (does === 'destroy') assert.deepEqual([game.find('Saw'), game.find('Teeth')], [null, null]);
		else {
			game.runActions([{ do: 'set_active', target: 'Saw' }, { do: 'respawn', target: 'player' }]);
			heard.length = 0;
			slide(game, 2);
			assert.ok(heard.includes('respawn Me'), 'it bites again');
			assert.ok(near(sensorAt(game, 'Teeth').x, world(game, 'Saw').x, 0.02), 'and is where the saw has got to');
		}
		assert.deepEqual(game.errors, []);
		game.dispose();
	}
});

test('a coin and bars under a hidden gate are not there; opened, they are', LIMIT, async () => {
	const nodes = new Map([['Gate', box('Gate', [4, 3, 0.3])], ['Bars', box('Bars', [4, 3, 0.3])], ['Coin', box('Coin', [0.5, 0.5, 0.5])]]);
	nodes.get('Gate').position.set(0, 1.5, 12);
	const frame = new THREE.Group(); // not an entity
	nodes.get('Gate').add(frame);
	frame.add(nodes.get('Bars'), nodes.get('Coin'));
	nodes.get('Coin').position.set(0, -1, -6);
	nodes.get('Bars').position.set(0, 0, -3);
	const game = await play(
		[GROUND, SLIDER, { id: 'Coin', node: 'Coin', components: { collectible: { respawn: 2 } } }, { id: 'Bars', node: 'Bars', components: { body: {} } }, { id: 'Gate', node: 'Gate', active: false, components: { body: {} } }],
		{ installs, nodes },
	);
	slide(game, 3);
	assert.ok(world(game, 'Me').z > 13.5, `through all of it, at ${world(game, 'Me').z}`);
	assert.equal(game.vars.get('score'), 0);

	game.find('Gate').setActive(true);
	game.rules.respawn();
	slide(game, 1.5);
	assert.equal(game.vars.get('score'), 1);
	assert.equal(game.find('Coin').active, false, 'taken');
	seconds(game, 1);
	assert.ok(near(world(game, 'Me').z, 12 - 3 - 0.15 - 0.5, 0.05), `held by the bars, at ${world(game, 'Me').z}`);

	// Two seconds of play with the gate there: the time it's hidden doesn't count.
	game.rules.respawn();
	game.find('Gate').setActive(false);
	seconds(game, 5);
	assert.equal(game.find('Coin').active, false);
	game.find('Gate').setActive(true);
	assert.equal(game.find('Coin').active, false, 'the gate brings back what it took, not a coin somebody has');
	seconds(game, 2);
	assert.equal(game.find('Coin').active, true, 'its own time is up');
	assert.deepEqual(game.errors, []);
	game.dispose();
});

/** How the thing a volume sits under can be moved. `frames`: only drawn frames move it. */
const SPEED = 10;
class Slide extends Behaviour {
	fixedUpdate(dt) {
		this.entity.position.z += SPEED * dt;
	}
}
const MOVERS = {
	nothing: { components: {} },
	'a static body': { components: { body: { collider: 'box', size: [2, 1, 2] } } },
	mover: { components: { mover: { to: [0, 0, 60], speed: SPEED } } },
	script: { components: { script: { files: [{ src: 'slide.js' }] } } },
	'an animation clip': { components: { animation: { clip: 'Slide' } }, frames: true },
	'a dynamic body': { components: { body: { type: 'dynamic', collider: 'box', size: [2, 1, 2], friction: 0 } }, start: (game) => game.physics.setVelocity(game.find('Under'), new THREE.Vector3(0, 0, SPEED)) },
	character: { components: { character: {} }, controls: { move_y: 1 } },
	vehicle: { components: { vehicle: {} }, controls: { throttle: 1 } },
};
const PARENTS = {
	'a node': { def: { node: 'Under' }, nodes: () => [['Under', box('Under')]] },
	'a stretched node': { def: { node: 'Under' }, nodes: () => [['Under', box('Under')]], scale: [3, 1, 0.5] },
	'a primitive': { def: { primitive: { shape: 'box', size: [2, 1, 2] } } },
	'a marker': { def: {} },
};

for (const [kind, { def, nodes = () => [], scale = null }] of Object.entries(PARENTS)) {
	test(`a volume under ${kind} is where that is, whatever moves it, and so is one under the volume`, LIMIT, async () => {
		for (const [name, { components, frames, controls = {}, start }] of Object.entries(MOVERS)) {
			if (name === 'vehicle' && kind !== 'a node') continue;
			if (name === 'character' && scale) continue;
			const made = name === 'vehicle' ? [['Under', model()]] : nodes();
			for (const [, node] of made) if (name !== 'vehicle') node.position.set(0, 1, 0);
			if (scale) made[0][1].scale.fromArray(scale);
			const clip = new THREE.AnimationClip('Slide', 4, [new THREE.VectorKeyframeTrack('Under.position', [0, 4], [0, 1, 0, 0, 1, 4 * SPEED])]);
			const game = await play(
				[GROUND, { id: 'Under', ...def, ...(def.node ? {} : at(0, 1, 0)), components }, { id: 'Pad', parent: 'Under', ...at(0, 1, 3), components: { hazard: { size: [1, 1, 1] } } }, { id: 'Tip', parent: 'Pad', ...at(1, 0, 0), components: { trigger: {} } }],
				{ installs, nodes: new Map(made), scripts: { 'slide.js': Slide }, animations: [clip] },
			);
			start?.(game);
			for (const [control, value] of Object.entries(controls)) game.input.setVirtual(control, value);
			const from = world(game, 'Under');
			let behind = 0;
			for (let i = 0; i < 90; i++) {
				if (frames) game.frame(1 / 60);
				else game.step(2);
				for (const id of ['Pad', 'Tip']) behind = Math.max(behind, sensorAt(game, id).distanceTo(world(game, id)));
			}
			const moved = world(game, 'Under').distanceTo(from);
			assert.deepEqual(game.errors, [], name);
			assert.ok(name === 'nothing' || name === 'a static body' ? moved < 1e-6 : moved > 4, `${name}: it moved ${moved} m`);
			// What a body leads is written after the step, and what's drawn after the last one: no more than one of either late.
			assert.ok(behind <= SPEED * (frames ? 1 / 60 : 1 / 120) + 0.02, `${name}: ${behind} m behind`);
			const [stretchX, , stretchZ] = scale || [1, 1, 1];
			const [under, pad, tip] = ['Under', 'Pad', 'Tip'].map((id) => world(game, id));
			assert.ok(near(pad.distanceTo(under), Math.hypot(1, 3 * stretchZ), 0.02) && near(tip.distanceTo(pad), stretchX, 0.02), `${name}: in the same place on it`);
			game.dispose();
		}
	});
}

test('a trigger under a truck fires where the truck is, and goes with it', LIMIT, async () => {
	const truck = model();
	const post = { id: 'Post', tags: ['post'], primitive: { shape: 'box', size: [0.5, 2, 0.5] }, ...at(2.5, 1, 25), components: { body: { type: 'kinematic' } } };
	const reach = { id: 'Reach', parent: 'Truck', ...at(2.5, 1, 0), components: { trigger: { size: [2, 2, 2], filter: 'post', on_enter: [{ do: 'add_score' }] } } };
	for (const off of [false, true]) {
		const game = await play([GROUND, post, { id: 'Truck', node: 'Truck', tags: ['player'], components: { vehicle: {} } }, reach], { installs, nodes: new Map([['Truck', truck.clone()]]) });
		let where = null;
		game.on('trigger_enter', () => (where ??= world(game, 'Truck').z));
		game.input.setVirtual('throttle', 1);
		seconds(game, 1);
		if (off) game.find('Truck').setActive(false);
		seconds(game, 3);
		assert.equal(game.vars.get('score'), off ? 0 : 1);
		if (!off) assert.ok(near(where, 25 - 1 - 0.25, 0.5), `beside the post, at ${where}`);
		if (off) {
			const stopped = world(game, 'Truck').z;
			game.find('Truck').setActive(true);
			seconds(game, 4);
			assert.ok(world(game, 'Truck').z > stopped + 5, 'it drives on');
			assert.equal(game.vars.get('score'), 1, 'and so does what is on it');
		}
		game.dispose();
	}
});

test('what carries a hazard is not hurt by it; whoever it runs into is', LIMIT, async () => {
	const rammer = { id: 'Ram', node: 'Ram', tags: ['player'], components: { vehicle: {}, health: { max: 3 } } };
	const blade = { id: 'Blade', parent: 'Ram', ...at(0, 0.5, 2), components: { hazard: { size: [2, 1, 1] } } };
	const crate = { id: 'Crate', primitive: { shape: 'box' }, ...at(0, 0.5, 14), components: { body: { type: 'dynamic' }, health: { max: 1 } } };
	const game = await play([GROUND, rammer, blade, crate], { installs, nodes: new Map([['Ram', model()]]) });
	seconds(game, 2);
	assert.equal(game.player.get('health').value, 3);
	game.input.setVirtual('throttle', 1);
	seconds(game, 3);
	assert.equal(game.find('Crate'), null, 'an enemy with no health left is gone');
	assert.equal(game.player.get('health').value, 3);
	assert.deepEqual([game.state, game.errors], ['playing', []]);
	game.dispose();
});

test('a saw spawned twice brings its blade, its guard and its teeth each time, and takes only its own away', LIMIT, async () => {
	// A prefab as a scene has it: a mesh with another in a plain group under it, a box made here and a marker with no mesh.
	const saw = () => {
		const nodes = new Map([['Saw', box('Saw', [1, 1, 1])], ['Blade', box('Blade', [1, 3, 1])]]);
		const holder = new THREE.Group();
		holder.position.set(0, 2, 0);
		nodes.get('Saw').add(holder);
		holder.add(nodes.get('Blade'));
		nodes.get('Saw').position.set(0, 0.5, -40);
		return nodes;
	};
	const entities = [
		GROUND, SLIDER,
		{ id: 'Saw', node: 'Saw', active: false, components: { body: { type: 'kinematic' }, mover: { to: [4, 0, 0], speed: 2 } } },
		{ id: 'Blade', node: 'Blade', parent: 'Saw', components: { body: { type: 'kinematic' }, spinner: { speed: 1 } } },
		{ id: 'Guard', parent: 'Blade', primitive: { shape: 'box', size: [0.2, 0.2, 0.2] }, ...at(0, 2, 0), components: { body: {} } },
		{ id: 'Teeth', parent: 'Saw', ...at(-2, 0, 0), components: { hazard: { size: [1, 2, 1], damage: 'respawn', on_hit: [{ do: 'add_var', name: 'bites' }] } } },
	];
	const parts = ['', '/Blade', '/Guard', '/Teeth'];
	const game = await play(entities, { installs, nodes: saw() });
	const [entitiesBefore, bodies] = [game.entities.size, game.physics.world.bodies.len()];
	/** How big each shape on an entity's body is, whatever kind it is. */
	const shapes = (id) => {
		const { rigid } = game.physics.records.get(game.find(id));
		return Array.from({ length: rigid.numColliders() }, (_, i) => {
			const collider = rigid.collider(i);
			const points = collider.vertices();
			const size = points ? [0, 1, 2].map((axis) => 2 * Math.max(...points.filter((_value, n) => n % 3 === axis))) : Object.values(collider.halfExtents()).map((half) => 2 * half);
			return [collider.isSensor(), ...size.map((side) => Math.round(side * 100) / 100)];
		});
	};
	const heard = listen(game);
	// The teeth pass the player's track, x = 0, two metres to the left of the saw's middle.
	for (const z of [8, 16]) game.runActions([{ do: 'spawn', source: 'Saw', at: [0, 0.5, z] }]);
	await new Promise((resolve) => setTimeout(resolve, 0));
	const [near8, near16] = ['Saw#1', 'Saw#2'];
	assert.equal(game.entities.size, entitiesBefore + 8);
	assert.equal(game.physics.world.bodies.len(), bodies + 8);
	for (const id of [near8, near16]) {
		for (const part of parts) {
			assert.ok(game.find(id + part).active, id + part);
			assert.deepEqual(shapes(id + part), shapes(part.slice(1) || 'Saw'), `${id + part} is as big as what it's a copy of`);
		}
	}
	// What's under the saw is no part of the saw's own body: that's as high as the saw.
	assert.deepEqual([...new Set(shapes(near8).map(([, , high]) => high))], [1]);
	assert.deepEqual([...new Set(shapes(`${near8}/Blade`).map(([, , high]) => high))], [3]);
	assert.deepEqual(shapes(`${near8}/Teeth`), [[true, 1, 2, 1]]);

	let off = 0;
	const track = (count) => {
		for (let i = 0; i < count * 120; i++) {
			game.step(1);
			for (const [id, z] of [[near8, 8], [near16, 16]]) {
				if (!game.find(id)) continue;
				const [carrier, teeth] = [world(game, id), sensorAt(game, `${id}/Teeth`)];
				off = Math.max(off, teeth.distanceTo(carrier.add(new THREE.Vector3(-2, 0, 0))));
				assert.ok(near(teeth.z, z, 1e-3));
			}
		}
	};
	const from = world(game, near8).x;
	track(1);
	assert.ok(near(world(game, near8).x - from, 2, 0.05), 'they move');
	assert.ok(off <= 2 / 120 + 1e-3, `each one's teeth go with it: ${off} m off`);

	// Both bite, in their own places. The teeth are at x = 0 a second in, and twice every four seconds.
	const bitten = (id, z) => {
		heard.length = 0;
		for (let i = 0; i < 5 * 120 && !heard.includes('respawn Me'); i++) {
			game.physics.teleport(game.player, new THREE.Vector3(0, 0.6, z), new THREE.Quaternion());
			game.step(1);
		}
		assert.deepEqual([heard.includes(`trigger_enter ${id}/Teeth Me`), heard.includes('respawn Me')], [true, true], `${id}: ${heard}`);
		assert.ok(!heard.some((line) => line.startsWith('trigger_enter') && !line.includes(id)), `only ${id}: ${heard}`);
	};
	bitten(near8, 8);
	bitten(near16, 16);
	assert.equal(game.vars.get('bites'), 2);

	game.destroy(game.find(near8));
	assert.deepEqual([...game.entities.keys()].slice(entitiesBefore), parts.map((part) => near16 + part));
	assert.equal(game.physics.world.bodies.len(), bodies + 4);
	track(1);
	bitten(near16, 16);
	assert.equal(game.find('Teeth').active, false, 'the prefab is as it was');
	assert.deepEqual(game.errors, []);
	game.dispose();
});

test('`parent` in the list of a copied saw\'s teeth is their own saw', LIMIT, async () => {
	const post = (id, z) => ({ id, tags: ['post'], primitive: { shape: 'box' }, ...at(0, 0.5, z), components: { body: { type: 'kinematic' }, mover: { to: [6, 0, 0], speed: 3 } } });
	const teeth = (does) => ({ id: 'Teeth', ...at(0, 0, 0), components: { trigger: { size: [1, 1, 1], filter: 'post', once: true, on_enter: [does] } } });
	const saw = { id: 'Saw', active: false, primitive: { shape: 'box', size: [0.2, 0.2, 0.2] }, ...at(0, 0.5, -40) };
	const arm = new THREE.Group(); // Between the saw and its teeth, and not an entity
	const does = { destroy: { do: 'destroy' }, set_active: { do: 'set_active', active: false }, teleport: { do: 'teleport', to: [0, 30, 0] } };
	for (const [name, action] of Object.entries(does)) {
		const game = await play([GROUND, SLIDER, post('Post', 20), saw, { ...teeth({ ...action, target: 'parent' }), parent: 'Saw' }], { installs });
		game.find('Saw').object3d.add(arm);
		arm.add(game.find('Teeth').object3d);
		for (const z of [20, 26]) game.runActions([{ do: 'spawn', source: 'Saw', at: [4, 0.5, z] }]);
		await new Promise((resolve) => setTimeout(resolve, 0));
		seconds(game, 2); // The post gets to the first one only
		const [first, second] = ['Saw#1', 'Saw#2'].map((id) => game.find(id));
		if (name === 'destroy') assert.deepEqual([!first, !game.find('Saw#1/Teeth')], [true, true]);
		else assert.ok(first, name);
		if (name === 'set_active') assert.deepEqual([first.active, game.find('Saw#1/Teeth').active], [false, false]);
		if (name === 'teleport') assert.ok(near(world(game, 'Saw#1/Teeth').y, 30, 0.01));
		assert.ok(second.active && near(world(game, 'Saw#2/Teeth').z, 26, 1e-6) && near(world(game, 'Saw#2').y, 0.5, 1e-6), `${name}: not the other copy`);
		assert.ok(near(world(game, 'Saw').z, -40, 1e-6), `${name}: not the original`);
		assert.deepEqual(game.errors, []);

		// Nothing above: one error for it, nothing done to anybody, and the rest of the list runs.
		const me = world(game, 'Me');
		game.runActions([{ ...action, target: 'parent' }, { do: 'add_score', value: 7 }], { entity: second, other: game.player });
		assert.deepEqual(game.errors.map(({ where }) => where), [`action:${name}`]);
		assert.match(game.errors[0].message, /no entity above/);
		assert.deepEqual([second.active, game.player.active, world(game, 'Me').distanceTo(me), game.vars.get('score')], [true, true, 0, 7]);
		game.dispose();
	}
});

test('`parent` is the same in `on_zero`, `on_collect`, `on_hit` and `on_exit`, for the source and for a copy', LIMIT, async () => {
	const list = [{ do: 'set_active', target: 'parent', active: false }];
	const zone = { size: [1, 1, 1] };
	const parts = {
		on_zero: { health: { max: 1, on_zero: list } },
		on_collect: { collectible: { ...zone, on_collect: list } },
		on_hit: { hazard: { ...zone, damage: 0, on_hit: list } },
		on_exit: { trigger: { ...zone, on_exit: list } },
	};
	for (const [name, components] of Object.entries(parts)) {
		const game = await play([GROUND, SLIDER, { id: 'Cart', ...at(20, 0.6, 0) }, { id: 'Part', parent: 'Cart', components }], { installs });
		game.spawn('Cart', { id: 'Copy', position: [40, 0.6, 0] });
		await new Promise((resolve) => setTimeout(resolve, 0));
		const on = () => ['Cart', 'Copy'].map((id) => game.find(id).active);
		const visit = (id) => {
			if (name === 'on_zero') game.find(id).get('health').damage(1, game.player);
			for (const x of [world(game, id).x, 0]) {
				game.physics.teleport(game.player, new THREE.Vector3(x, 0.6, 0), new THREE.Quaternion());
				game.step(4);
			}
		};
		visit('Copy/Part');
		assert.deepEqual(on(), [true, false], `${name}: the copy's own`);
		visit('Part');
		assert.deepEqual(on(), [false, false], `${name}: the source's own`);
		assert.deepEqual([game.player.active, game.errors], [true, []], name);
		game.dispose();
	}
});
