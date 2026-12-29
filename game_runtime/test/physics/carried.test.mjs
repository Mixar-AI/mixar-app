// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Sensors that ride on something: they are where it is, and it is no visitor of theirs.

import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three/webgpu';

import { install as installCharacter } from '../../src/character/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { install as installVehicle } from '../../src/vehicle/index.js';
import { model } from '../vehicle/helpers.mjs';
import { GROUND, LIMIT, near, play, struck } from './helpers.mjs';

const installs = [installPhysics, installCharacter, installVehicle];
const at = (x, y, z) => ({ transform: { position: [x, y, z] } });
const zone = (id, parent, position, size = [1, 1, 1], more = {}) => ({ id, parent, ...at(...position), components: { body: { sensor: true, size, ...more } } });
const listen = (game) => {
	const heard = [];
	for (const name of ['trigger_enter', 'trigger_exit']) game.on(name, ({ entity, other }) => heard.push(`${name.slice(8)} ${entity.id} ${other.id}`));
	return heard;
};
const FAST = 30; // m/s, 0.25 m a step

/** What carries, and what makes it go. */
const CARRIERS = {
	vehicle: { def: { node: 'Me', components: { vehicle: {} } }, nodes: () => new Map([['Me', model()]]), go: (game) => game.input.setVirtual('throttle', 1) },
	character: { def: { ...at(0, 0.9, 0), primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, components: { character: { speed: FAST } } }, go: (game) => game.input.setVirtual('move_y', 1) },
	'a dynamic body': {
		def: { ...at(0, 1, 0), primitive: { shape: 'box', size: [1, 1, 1] }, components: { body: { type: 'dynamic', friction: 0 } } },
		go: (game) => (game.physics.setVelocity(game.find('Me'), [3, 4, FAST]), game.find('Me').body.setAngvel({ x: 0, y: 3, z: 1 }, true)),
	},
};

for (const [name, { def, nodes = () => new Map(), go }] of Object.entries(CARRIERS)) {
	test(`a sensor on a ${name.replace('a ', '')} is where its object is after every step, and so is one on that sensor`, LIMIT, async () => {
		const game = await play([GROUND, { id: 'Me', ...def }, zone('Pad', 'Me', [0, 1, 3]), zone('Tip', 'Pad', [1, 0, 0]), zone('Kin', 'Me', [0, 2, 0], [1, 1, 1], { type: 'kinematic' })], { installs, nodes: nodes() });
		const heard = listen(game);
		game.step(60);
		go(game);
		let worst = 0;
		let fastest = 0;
		const [place, turn, spin] = [new THREE.Vector3(), new THREE.Vector3(), new THREE.Quaternion()];
		for (let i = 0; i < 480; i++) {
			const before = game.find('Pad').object3d.getWorldPosition(turn).clone();
			game.step(1);
			for (const id of ['Pad', 'Tip', 'Kin']) {
				const { object3d, body } = game.find(id);
				worst = Math.max(worst, object3d.getWorldPosition(place).distanceTo(body.translation()), object3d.getWorldQuaternion(spin).angleTo(new THREE.Quaternion().copy(body.rotation())));
			}
			fastest = Math.max(fastest, game.find('Pad').object3d.getWorldPosition(place).distanceTo(before) * 120);
			// Drawing puts the car between two steps, and that must not reach the physics.
			if (i % 3 === 0) game.frame(1 / 240);
		}
		assert.ok(fastest > 20, `it moves: ${fastest} m/s`);
		assert.ok(worst < 1e-3, `at worst ${worst} m or rad behind`);
		assert.deepEqual([heard, game.errors, game.physics.warnings], [[], [], []]);
	});
}

test('what a sensor on a fast car runs into is heard in the step it does', LIMIT, async () => {
	const post = { id: 'Post', primitive: { shape: 'box', size: [0.5, 2, 0.5] }, ...at(2.5, 1, 90), components: { body: { type: 'kinematic' } } };
	const game = await play([GROUND, post, { id: 'Me', node: 'Me', components: { vehicle: {} } }, zone('Reach', 'Me', [2.5, 1, 0], [2, 2, 2])], { installs, nodes: CARRIERS.vehicle.nodes() });
	const heard = [];
	const front = () => game.find('Reach').object3d.getWorldPosition(new THREE.Vector3()).z + 1 - 89.75; // How far its front is past the post's
	for (const name of ['trigger_enter', 'trigger_exit']) game.on(name, () => heard.push(name, front()));
	CARRIERS.vehicle.go(game);
	let step = 0;
	let last = front();
	for (let i = 0; i < 1200 && heard.length < 4; i++) {
		game.step(1);
		if (heard.length < 4) step = front() - last;
		last = front();
	}
	const [enter, inside, exit, out] = heard;
	assert.deepEqual([enter, exit], ['trigger_enter', 'trigger_exit']);
	assert.ok(step > 0.15, `it is fast: ${step} m a step`);
	assert.ok(inside >= 0 && inside <= step, `${inside} m in, at ${step} m a step`);
	// Rapier says two have parted a step after they did, whatever the sensor is on.
	assert.ok(out - 2.5 >= 0 && out - 2.5 <= step * 2 + 0.01, `${out - 2.5} m out, at ${step} m a step`);
});

test('a ray that asks for sensors finds one on a car where it now is', LIMIT, async () => {
	const game = await play([GROUND, { id: 'Me', ...CARRIERS.vehicle.def }, zone('Sign', 'Me', [0, 4, 0], [1, 1, 0.1])], { installs, nodes: CARRIERS.vehicle.nodes() });
	CARRIERS.vehicle.go(game);
	for (let i = 0; i < 5; i++) {
		game.step(120);
		const { z } = game.find('Sign').object3d.getWorldPosition(new THREE.Vector3());
		for (const sensors of [false, true]) {
			const hit = game.physics.raycast([0, 4, z + 5], [0, 0, -1], 20, { sensors });
			assert.equal(struck(hit), sensors ? 'Sign' : null);
			if (sensors) assert.ok(near(hit.distance, 4.9, 0.002), `${hit.distance} m`);
		}
	}
});

test('a trigger on a car never reports that car, whoever listens, and still reports another', LIMIT, async () => {
	const car = (id, z, more = {}) => [{ id, node: id, components: { vehicle: { controls: 'none', ...more } } }, [id, Object.assign(model(), { name: id })], z];
	const cars = [car('Mine', 0), car('Other', 25)];
	for (const [, [, node], z] of cars) node.position.z = z;
	// All over the car, on something on the car, on it as a component of its own body, and made by another package.
	const zones = [zone('Around', 'Mine', [0, 0.7, 0], [3, 2, 6]), zone('Nested', 'Around', [0, 0, 0], [3, 2, 6]), { id: 'Asked', parent: 'Mine', ...at(0, 0.7, 0) }];
	const game = await play([GROUND, ...cars.map(([def]) => def), ...zones], { installs, nodes: new Map(cars.map(([, node]) => node)), start: false });
	game.physics.ensureSensor(game.find('Asked'), { size: [3, 2, 6] });
	const heard = listen(game);
	const own = [];
	for (const id of ['Mine', 'Other', 'Around', 'Nested', 'Asked']) for (const name of ['trigger_enter', 'trigger_exit']) game.find(id).on(name, ({ trigger, other }) => own.push(`${id}: ${name.slice(8)} ${trigger.id} ${other.id}`));
	game.start();
	game.step(240);
	assert.deepEqual([heard, own], [[], []], 'standing there');

	game.find('Mine').get('vehicle').setInput({ throttle: 0.3 });
	for (let i = 0; i < 1200 && heard.length < 3; i++) game.step(1);
	assert.deepEqual(heard.sort(), ['enter Around Other', 'enter Asked Other', 'enter Nested Other']);
	game.physics.teleport(game.find('Mine'), [0, 0.1, -60]);
	game.step(5);
	assert.deepEqual(heard.slice(3).sort(), ['exit Around Other', 'exit Asked Other', 'exit Nested Other']);
	assert.ok(!own.some((line) => line.endsWith(' Mine')), own.join(', '));
	assert.deepEqual([game.errors, game.physics.warnings], [[], []]);
});

test('nor does one on a character or a crate, and what it stands beside still does', LIMIT, async () => {
	for (const name of ['character', 'a dynamic body']) {
		const beside = { id: 'Beside', primitive: { shape: 'box', size: [0.4, 0.4, 0.4] }, ...at(1.2, 0.2, 0), components: { body: { type: 'dynamic' } } };
		const game = await play([GROUND, beside, { id: 'Me', ...CARRIERS[name].def }, zone('Aura', 'Me', [0, 0, 0], [4, 3, 4])], { installs, start: false });
		const heard = listen(game);
		game.start();
		game.step(120);
		assert.deepEqual(heard, ['enter Aura Beside'], name);
		game.physics.teleport(game.find('Me'), [0, 1, 40]);
		game.step(60);
		assert.deepEqual(heard, ['enter Aura Beside', 'exit Aura Beside'], name);
	}
});

test('a sensor beside a car, not on it, does report it; and a solid thing on a mover still pushes', LIMIT, async () => {
	const lift = { id: 'Lift', ...at(0, 0.5, 30), components: {} };
	const plate = { id: 'Plate', parent: 'Lift', primitive: { shape: 'box', size: [4, 0.4, 4] }, components: { body: {} } };
	const crate = { id: 'Crate', primitive: { shape: 'box', size: [1, 1, 1] }, ...at(0, 1.3, 30), components: { body: { type: 'dynamic' } } };
	const game = await play([GROUND, { id: 'Me', ...CARRIERS.vehicle.def }, { id: 'Gate', ...at(0, 0.7, 0), components: { body: { sensor: true, size: [3, 2, 6] } } }, lift, plate, crate], { installs, nodes: CARRIERS.vehicle.nodes(), start: false });
	const heard = listen(game);
	game.start();
	for (let i = 0; i < 240; i++) {
		game.find('Lift').position.y += 0.01;
		game.step(1);
	}
	assert.deepEqual(heard, ['enter Gate Me']);
	assert.ok(Math.abs(game.find('Crate').position.y - (0.5 + 2.4 + 0.2 + 0.5)) < 0.05, `the lift carries it: ${game.find('Crate').position.y}`);
});

test('a solid thing a script puts on a car keeps the speed it is moved at, so that it pushes what it meets', LIMIT, async () => {
	const game = await play([GROUND, { id: 'Me', ...CARRIERS.vehicle.def }, { id: 'Plough', parent: 'Me', ...at(0, 0.6, 4) }], { installs, nodes: CARRIERS.vehicle.nodes() });
	game.physics.addBody(game.find('Plough'), { type: 'kinematic', collider: 'box', size: [2, 0.6, 0.4] });
	CARRIERS.vehicle.go(game);
	game.step(240);
	const [plough, car] = ['Plough', 'Me'].map((id) => game.find(id).body.linvel().z);
	assert.ok(car > 10 && near(plough, car, 0.5), `${plough} and ${car} m/s`);
});
