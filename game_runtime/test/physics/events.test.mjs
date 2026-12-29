// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Component } from '../../src/core/component.js';
import { install } from '../../src/physics/index.js';
import { GROUND, LIMIT, land, near, play } from './helpers.mjs';

/** What `trigger` and `collectible` do: ask for a sensor and nothing else. */
class Zone extends Component {
	static type = 'zone_test';
	init() {
		this.game.physics.ensureSensor(this.entity, this.props);
	}
}
const installs = [install, (registry) => registry.registerComponent(Zone)];
const BALL = (position, body = {}) => ({ id: 'Ball', primitive: { shape: 'sphere', radius: 0.25 }, transform: { position }, components: { body: { type: 'dynamic', ...body } } });
const log = (game, names) => {
	const heard = [];
	for (const name of names) game.on(name, (event) => heard.push([name, event.entity.id, event.other && event.other.id, event]));
	return heard;
};
const brief = (heard) => heard.map(([name, entity, other]) => `${name} ${entity} ${other}`);

test('a sensor fires enter and exit once each, for a falling body and for a kinematic one', LIMIT, async () => {
	const zone = { id: 'Zone', transform: { position: [0, 5, 0] }, components: { zone_test: { size: [2, 1, 2] } } };
	for (const type of ['dynamic', 'kinematic']) {
		const game = await play([GROUND, zone, BALL([0, 8, 0], { type })], { installs });
		const heard = log(game, ['trigger_enter', 'trigger_exit']);
		const own = [];
		game.find('Ball').on('trigger_enter', (event) => own.push(event.trigger.id));
		for (let i = 0; i < 180; i++) {
			if (type === 'kinematic') game.find('Ball').position.y -= 0.04;
			game.step(1);
		}
		assert.deepEqual(brief(heard), ['trigger_enter Zone Ball', 'trigger_exit Zone Ball'], type);
		assert.deepEqual(own, ['Zone'], 'the visitor hears it too, and the game hears it once');
		assert.deepEqual(game.errors, []);
	}
});

test('the ground, other sensors and a compound body cause no extra events', LIMIT, async () => {
	const game = await play([
		{ id: 'Ground', node: 'Land', components: { body: {} } },
		{ id: 'Zone', transform: { position: [0, 0.5, 0] }, components: { zone_test: { size: [4, 2, 4] } } },
		{ id: 'Other', transform: { position: [0, 0.5, 0] }, components: { zone_test: { size: [4, 2, 4] } } },
		{ id: 'Pair', primitive: { shape: 'box' }, transform: { position: [0, 4, 0] }, components: { body: { type: 'dynamic' } } },
		{ id: 'Second', parent: 'Pair', primitive: { shape: 'box' }, transform: { position: [1.5, 0, 0] } },
	], { installs, nodes: new Map([['Land', land(20, 4)]]) });
	assert.equal(game.physics.records.get(game.find('Pair')).handles.length, 2, 'a part with no components belongs to its parent');
	const heard = log(game, ['trigger_enter', 'trigger_exit']);
	game.step(240);
	assert.deepEqual(brief(heard).sort(), ['trigger_enter Other Pair', 'trigger_enter Zone Pair']);
	game.physics.teleport(game.find('Pair'), [50, 5, 0]);
	game.step(5);
	assert.equal(heard.length, 4);
	assert.equal(heard[3][0], 'trigger_exit');
});

test('leaving by being switched off or destroyed is still an exit', LIMIT, async () => {
	for (const way of ['setActive', 'destroy', 'remove']) {
		const game = await play([
			{ id: 'Zone', components: { zone_test: { size: [4, 4, 4] } } },
			BALL([0, 0, 0], { gravity_scale: 0 }),
		], { installs });
		const heard = log(game, ['trigger_enter', 'trigger_exit']);
		game.step(3);
		if (way === 'setActive') game.find('Ball').setActive(false);
		else if (way === 'destroy') game.find('Ball').destroy();
		else game.find('Ball').remove('body');
		game.step(3);
		assert.deepEqual(brief(heard), ['trigger_enter Zone Ball', 'trigger_exit Zone Ball'], way);
		assert.equal(game.physics.records.size, way === 'setActive' ? 2 : 1);
		assert.deepEqual(game.errors, []);
	}
});

test('a sensor is fitted to a mesh, put round a solid body, and rides a moving parent', LIMIT, async () => {
	const coin = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.3, 0.05).rotateX(Math.PI / 2), new THREE.MeshBasicMaterial());
	coin.position.set(0, 1, 0);
	const game = await play([
		{ id: 'Coin', node: 'Coin', components: { zone_test: {} } },
		{ id: 'Spikes', primitive: { shape: 'box', size: [2, 1, 2] }, transform: { position: [10, 0.5, 0] }, components: { body: {}, zone_test: {} } },
		{ id: 'Cart', transform: { position: [20, 0, 0] }, primitive: { shape: 'box' }, components: { body: { type: 'kinematic' } } },
		{ id: 'Rider', parent: 'Cart', transform: { position: [0, 3, 0] }, components: { zone_test: { size: [1, 1, 1] } } },
		BALL([0, 4, 0]),
		{ ...BALL([10, 4, 0]), id: 'Ball2' },
		{ ...BALL([30, 3, 0], { gravity_scale: 0 }), id: 'Ball3' },
	], { installs, nodes: new Map([['Coin', coin]]) });
	const heard = log(game, ['trigger_enter', 'collision']);
	for (let i = 0; i < 240; i++) {
		game.find('Cart').position.x += 0.05;
		game.step(1);
	}
	const lines = brief(heard);
	assert.ok(lines.includes('trigger_enter Coin Ball'), lines.join() + JSON.stringify(game.errors) + game.physics.warnings);
	assert.ok(lines.includes('trigger_enter Spikes Ball2'), 'landing on a solid hazard sets it off');
	assert.ok(lines.includes('collision Spikes Ball2'), 'and it is still solid');
	assert.ok(lines.includes('trigger_enter Rider Ball3'));
	assert.ok(near(game.find('Ball2').position.y, 1.25, 0.02));
	assert.equal(coin.position.y, 1, 'nothing moved the coin');
});

test('a collision is told once to both sides, with how hard, where and which way', LIMIT, async () => {
	const game = await play([GROUND, BALL([0, 3, 0], { mass: 10, restitution: 0 })], { installs });
	const heard = log(game, ['collision']);
	game.step(240);
	assert.deepEqual(brief(heard).sort(), ['collision Ball Ground', 'collision Ground Ball']);
	const [, , , event] = heard.find(([, entity]) => entity === 'Ball');
	// It fell 2.75 m, so 10 kg arrived at 7.35 m/s.
	assert.ok(near(event.impulse, 73.5, 8), `impulse ${event.impulse}`);
	assert.ok(near(event.normal.y, 1, 1e-3), 'away from the ground, towards the ball');
	assert.ok(near(event.point.y, 0, 0.05));
	const [, , , mirror] = heard.find(([, entity]) => entity === 'Ground');
	assert.ok(near(mirror.normal.y, -1, 1e-3));
});

test('a listener may destroy the bodies it is told about', LIMIT, async () => {
	const game = await play([GROUND, BALL([0, 1, 0]), { ...BALL([0.1, 1.6, 0]), id: 'Ball2' }], { installs });
	game.on('collision', ({ entity }) => {
		if (entity.id.startsWith('Ball')) entity.destroy();
	});
	game.step(240);
	assert.ok(game.find('Ball') === null);
	assert.equal(game.physics.records.size, 1);
	assert.deepEqual(game.errors, []);
});

test('a spawned copy gets its own body, even when the steps run before its init', LIMIT, async () => {
	const game = await play([GROUND, BALL([0, 3, 0])], { installs });
	const copy = game.spawn('Ball', { position: [5, 3, 0] });
	game.step(1);
	await new Promise((resolve) => setImmediate(resolve));
	game.step(240);
	assert.ok(near(copy.position.y, 0.25, 0.01));
	assert.ok(near(copy.position.x, 5, 0.01));
	assert.notEqual(copy.body, game.find('Ball').body);
	const gone = game.spawn('Ball', { position: [8, 3, 0] });
	gone.destroy();
	await new Promise((resolve) => setImmediate(resolve));
	assert.equal(game.physics.records.size, 3, 'one destroyed before its init leaves nothing behind');
	assert.deepEqual(game.errors, []);
});

test('a body inside a car or beside a character is ignored, with a warning', LIMIT, async () => {
	class Vehicle extends Component {
		static type = 'vehicle';
	}
	const game = await play([
		{ id: 'Car', primitive: { shape: 'box' }, components: { vehicle: {}, body: {} } },
		{ id: 'Door', parent: 'Car', primitive: { shape: 'box' }, components: { body: {} } },
	], { installs: [...installs, (registry) => registry.registerComponent(Vehicle)] });
	assert.equal(game.physics.records.size, 0);
	assert.equal(game.physics.warnings.length, 2);
	assert.match(game.physics.warnings[1], /"Door" is part of "Car"/);
});
