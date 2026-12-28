// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three/webgpu';

import { install as installGameplay } from '../../src/gameplay/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { install as installRules } from '../../src/rules/index.js';
import { install as installVehicle } from '../../src/vehicle/index.js';
import { GROUND, LIMIT, near, play } from '../physics/helpers.mjs';
import { model } from './helpers.mjs';

const GATE = { id: 'Gate', transform: { position: [0, 2, 500] }, components: { checkpoint: { index: 0 } } };

/** The player's car and a rival a script drives, side by side on the start line of a race. */
async function grid({ ground = GROUND, countdown = 3 } = {}) {
	const nodes = new Map(['Me', 'Rival'].map((name) => [name, model()]));
	nodes.get('Rival').position.x = 6;
	const car = (id, controls, tags) => ({ id, node: id, tags, components: { vehicle: { controls } } });
	const game = await play([ground, GATE, car('Me', 'player', ['player']), car('Rival', 'none', [])], {
		installs: [installPhysics, installVehicle, installGameplay, installRules],
		nodes,
		prepare: (made) => (made.manifest.rules = { mode: 'race', laps: 1, countdown }),
	});
	return { game, me: game.find('Me'), rival: game.find('Rival') };
}

test('nobody drives before "go", player or script, and then both go at once', LIMIT, async () => {
	const { game, me, rival } = await grid();
	rival.get('vehicle').setInput({ throttle: 1 });
	game.input.setVirtual('throttle', 1);
	assert.equal(game.rules.countdown, 3);
	game.step(120 * 2.95);
	for (const car of [me, rival]) assert.ok(Math.abs(car.position.z) < 0.05, `${car.id} is at ${car.position.z} before "go"`);
	assert.ok(rival.get('vehicle').rpm < 2000, 'nor does it rev');
	game.step(120 * 2.05);
	assert.equal(game.rules.countdown, null);
	assert.ok(rival.position.z > 8, `${rival.position.z}`);
	assert.ok(near(me.position.z, rival.position.z, 0.1), `me ${me.position.z}, the rival ${rival.position.z}`);
	assert.deepEqual(game.errors, []);
});

test('on a slope both wait where they are', LIMIT, async () => {
	const tilt = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), THREE.MathUtils.degToRad(10));
	const { game, me, rival } = await grid({ ground: { ...GROUND, transform: { rotation: tilt.toArray() } } });
	game.step(60);
	const start = [me, rival].map((car) => car.position.z);
	game.step(120 * 2.4);
	[me, rival].forEach((car, i) => assert.ok(Math.abs(car.position.z - start[i]) < 0.1, `${car.id} rolled ${car.position.z - start[i]} m`));
});

test('with no countdown a script drives from the first step', LIMIT, async () => {
	const { game, rival } = await grid({ countdown: 0 });
	rival.get('vehicle').setInput({ throttle: 1 });
	game.step(240);
	assert.ok(rival.position.z > 5, `${rival.position.z}`);
});
