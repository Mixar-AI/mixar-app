// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';

import * as THREE from 'three/webgpu';

import { PRESETS } from '../../src/vehicle/tune.js';
import { GROUND, LIMIT, struck } from '../physics/helpers.mjs';
import { drive, kmh, model, nose, run } from './helpers.mjs';

const PLAIN = { ...GROUND, primitive: { shape: 'plane', size: [20000, 1, 20000] } };
const SHAPES = {
	kart: { width: 1.3, height: 0.7, length: 1.9, radius: 0.14 },
	truck: { width: 2.5, height: 3, length: 7.5, radius: 0.5 },
};
const start = (preset, props = {}, options = {}) => drive({ preset, ...props }, { car: model(SHAPES[preset]), ground: PLAIN, ...options });

for (const preset of Object.keys(PRESETS)) {
	test(`${preset}: settles on its wheels without sinking, hopping or creeping`, LIMIT, async () => {
		const { game, entity, vehicle, car } = await start(preset, {}, { settle: 2 });
		const at = entity.position.clone();
		assert.ok(Math.abs(at.y) < 0.03, `rests at ${at.y}`);
		assert.equal(car.wheelsOnGround, 4);
		let bob = 0;
		run(game, 3, {}, () => (bob = Math.max(bob, Math.abs(entity.position.y - at.y))) < 9);
		assert.ok(bob < 0.002, `bobs by ${bob} m`);
		assert.ok(entity.position.distanceTo(at) < 0.05, `crept ${entity.position.distanceTo(at)}`);
		assert.equal(vehicle.snapshot().upside_down, false);
		assert.deepEqual(game.errors, []);
	});
}

/** km/h after 6 s flat out, from a standstill. */
const AFTER_SIX = { sport: [115, 160], rally: [115, 160], truck: [45, 80], kart: [95, 130], arcade: [120, 165] };
for (const [preset, [low, high]] of Object.entries(AFTER_SIX)) {
	test(`${preset}: six seconds flat out is ${low} to ${high} km/h, straight ahead`, LIMIT, async () => {
		const { game, entity, vehicle } = await start(preset);
		run(game, 6, { throttle: 1 });
		assert.ok(kmh(vehicle) > low && kmh(vehicle) < high, `${kmh(vehicle)} km/h`);
		assert.ok(entity.position.z > 40 && Math.abs(entity.position.x) < 1, entity.position.toArray().join());
		assert.ok(vehicle.gear > 1);
		const shot = vehicle.snapshot();
		assert.deepEqual(Object.keys(shot), ['speed', 'speed_kmh', 'rpm', 'gear', 'grounded', 'upside_down', 'throttle', 'steer']);
		assert.ok(shot.grounded && Math.abs(shot.speed_kmh - shot.speed * 3.6) < 0.2 && shot.rpm > 500, JSON.stringify(shot));
	});

	test(`${preset}: steers left for positive and right for negative`, LIMIT, async () => {
		for (const steer of [1, -1]) {
			const { game, entity, vehicle } = await start(preset);
			run(game, 2, { throttle: 0.5 });
			const yaw = vehicle.pose().yaw;
			run(game, 0.8, { throttle: 0.3, steer });
			const turned = vehicle.pose().yaw - yaw;
			assert.ok(turned * steer > 0.25, `turned ${turned} for ${steer}`);
			assert.ok(entity.position.x * steer > 0.1, `went to x ${entity.position.x} for ${steer}`); // +x is a +z car's left
			assert.equal(Math.sign(vehicle.snapshot().steer), steer);
		}
	});

	test(`${preset}: stays on its wheels through a flat-out slalom`, LIMIT, async () => {
		const { game, car } = await start(preset);
		run(game, 5, { throttle: 1 });
		let lowest = 1;
		run(game, 8, (t) => ({ throttle: 0.7, steer: Math.floor(t / 0.8) % 2 ? 1 : -1 }), () => (lowest = Math.min(lowest, car.up.y)) > 0);
		assert.ok(lowest > 0.95, `leant to up.y ${lowest}`);
	});
}

test('brakes to a stop in a sane distance, and stays stopped', LIMIT, async () => {
	const { game, entity, vehicle } = await start('sport');
	run(game, 20, { throttle: 1 }, () => kmh(vehicle) < 100);
	const from = entity.position.clone();
	run(game, 10, { brake: 1 }, () => vehicle.forwardSpeed > 0.5);
	const distance = entity.position.distanceTo(from);
	assert.ok(distance > 25 && distance < 50, `100 to 0 in ${distance} m`);
	run(game, 1, {});
	const rest = entity.position.clone();
	run(game, 2, {});
	assert.ok(entity.position.distanceTo(rest) < 0.05);
});

test('holding brake at a standstill reverses, and throttle then drives forward again', LIMIT, async () => {
	const { game, entity, vehicle } = await start('sport');
	run(game, 3, { brake: 1 });
	assert.ok(entity.position.z < -3, `z ${entity.position.z}`);
	assert.equal(vehicle.gear, -1);
	assert.ok(vehicle.forwardSpeed < -3);
	run(game, 4, { throttle: 1 });
	assert.ok(vehicle.forwardSpeed > 5 && vehicle.gear > 0, `${vehicle.forwardSpeed} in ${vehicle.gear}`);
});

test('the handbrake swings the back out', LIMIT, async () => {
	const { game, vehicle, car } = await start('rally');
	run(game, 10, { throttle: 1 }, () => kmh(vehicle) < 60);
	let slide = 0;
	run(game, 1, { steer: 1, handbrake: 1 }, () => (slide = Math.max(slide, Math.abs(Math.atan2(car.sideSpeed, car.forwardSpeed)))) < 9);
	assert.ok(slide > 0.35, `slid ${slide} rad`);
	assert.ok(car.up.y > 0.95);
});

test('ice grips less than tarmac, by the surface on the ground under it', LIMIT, async () => {
	const speeds = {};
	for (const surface of ['tarmac', 'ice', 'nonsense']) {
		const { game, vehicle, car } = await start('sport', {}, { ground: { ...PLAIN, components: { body: { surface } } } });
		run(game, 3, { throttle: 1 });
		speeds[surface] = vehicle.speed;
		assert.equal(car.wheels[0].surface, surface === 'nonsense' ? 'tarmac' : surface);
	}
	assert.ok(speeds.ice < speeds.tarmac * 0.5, JSON.stringify(speeds));
	assert.ok(Math.abs(speeds.nonsense - speeds.tarmac) < 0.1);
});

test('dropped on its roof it rights itself, says so, and drives off', LIMIT, async () => {
	const { game, entity, vehicle, car } = await start('sport', {}, { settle: 0.5 });
	const flips = [];
	entity.on('vehicle_flip', () => flips.push(1));
	game.physics.teleport(entity, [0, 2, 0]);
	car.body.setRotation({ x: 0, y: 0, z: 1, w: 0 }, true);
	run(game, 1.5, {});
	assert.ok(car.up.y < -0.8, `lies at up.y ${car.up.y}`);
	assert.equal(vehicle.snapshot().upside_down, true);
	run(game, 5, {});
	assert.ok(car.up.y > 0.98, `up.y ${car.up.y}`);
	assert.equal(flips.length, 1);
	const from = entity.position.clone();
	run(game, 3, { throttle: 1 });
	assert.ok(entity.position.distanceTo(from) > 10);
});

test('with auto_flip off it stays on its roof until reset', LIMIT, async () => {
	const { game, entity, vehicle, car } = await start('sport', { auto_flip: false }, { settle: 2 });
	car.body.setTranslation({ x: 0, y: 2, z: 0 }, true);
	car.body.setRotation({ x: 0, y: 0, z: 1, w: 0 }, true);
	run(game, 8, { throttle: 1 });
	assert.ok(car.up.y < -0.8);
	run(game, 0.1, { reset: 1 });
	run(game, 1, {});
	assert.ok(car.up.y > 0.98 && car.wheelsOnGround === 4, `up.y ${car.up.y}`);
	assert.ok(vehicle.speed < 0.2 && Math.abs(entity.position.y) < 0.05);
});

test('driven off an edge, reset puts it back on top, on its wheels', LIMIT, async () => {
	const deck = { id: 'Deck', primitive: { shape: 'box', size: [20, 1, 60] }, transform: { position: [0, 9.5, 0] }, components: { body: {} } };
	const parked = model();
	parked.position.set(0, 10, -20);
	const { game, entity, vehicle, car } = await drive({ preset: 'arcade' }, { car: parked, more: [deck] });
	assert.ok(Math.abs(entity.position.y - 10) < 0.05, `starts at ${entity.position.toArray()}`);
	const lands = [];
	entity.on('vehicle_land', (event) => lands.push(event.speed));
	run(game, 12, { throttle: 1 }, () => entity.position.y > 3);
	assert.ok(entity.position.z > 30, `left at z ${entity.position.z}`);
	run(game, 1, {});
	assert.ok(lands.length >= 1 && lands[0] > 5, `landed at ${lands}`);
	assert.ok(car.up.y > 0.9, `landed at up.y ${car.up.y}`);
	vehicle.reset();
	run(game, 1.5, {});
	assert.ok(Math.abs(entity.position.y - 10) < 0.05 && Math.abs(entity.position.z) < 30, `reset to ${entity.position.toArray()}`);
	assert.equal(car.wheelsOnGround, 4);
});

test('reset(position, yaw) puts it there, facing that way, clear of the ground', LIMIT, async () => {
	const { game, entity, vehicle } = await start('sport');
	run(game, 2, { throttle: 1 });
	vehicle.reset([30, -0.4, 12], Math.PI / 2);
	assert.equal(vehicle.speed, 0);
	run(game, 1, {});
	assert.ok(Math.abs(entity.position.x - 30) < 0.1 && Math.abs(entity.position.z - 12) < 0.1 && Math.abs(entity.position.y) < 0.03, entity.position.toArray().join());
	assert.ok(nose(entity).x > 0.99, 'yaw of a quarter turn left of +z is +x');
	run(game, 2, { throttle: 1 });
	assert.ok(entity.position.x > 35);
});

test('scripts drive it with setInput, `controls: "none"` ignores the player, null gives it back', LIMIT, async () => {
	const { game, entity, vehicle } = await start('sport', { controls: 'none' });
	run(game, 2, { throttle: 1 });
	assert.ok(entity.position.length() < 0.1);
	vehicle.setInput({ throttle: 1 });
	run(game, 2, {});
	assert.ok(entity.position.z > 5);
	vehicle.setInput({ throttle: 0, brake: 1 });
	run(game, 20, {}, () => vehicle.forwardSpeed > 0.5);
	vehicle.setInput(null);
	run(game, 1, {});
	assert.ok(vehicle.speed < 0.5);
});

test('spin, steer and suspension show on the wheel nodes, and only the front ones steer', LIMIT, async () => {
	const { game, entity, vehicle, car } = await start('sport');
	const part = (name) => entity.object3d.getObjectByName(name);
	/** Which way a wheel's axle points, in the car. */
	const axle = (name) => entity.object3d.updateMatrixWorld(true) || new THREE.Vector3(1, 0, 0).transformDirection(new THREE.Matrix4().multiplyMatrices(entity.object3d.matrixWorld.clone().invert(), part(name).matrixWorld));
	const middle = (name) => entity.object3d.worldToLocal(new THREE.Box3().setFromObject(part(name)).getCenter(new THREE.Vector3()));
	game.frame(1 / 60);
	const before = part('part_wheel_fl').matrix.clone();
	const rest = middle('part_wheel_fl');
	for (let i = 0; i < 90; i++) {
		game.input.setVirtual('throttle', 1);
		game.input.setVirtual('steer', i > 30 ? 1 : 0);
		game.frame(1 / 60);
	}
	assert.ok(car.wheels[0].angle > 5, 'rolled');
	assert.ok(!part('part_wheel_fl').matrix.equals(before));
	assert.ok(axle('part_wheel_fl').z < -0.1, `front axle ${axle('part_wheel_fl').toArray()}`); // Turned left: the left end of the axle goes back
	assert.ok(Math.abs(axle('part_wheel_rl').z) < 1e-6);
	assert.ok(middle('part_wheel_fl').distanceTo(rest) < 0.1, 'turns about its own middle');
	assert.ok(vehicle.speed > 3);
});

test('a script that moves the object carries the car along at speed; physics.teleport stops it', LIMIT, async () => {
	const { game, entity, vehicle } = await start('sport');
	run(game, 3, { throttle: 1 });
	const before = vehicle.speed;
	entity.position.x += 5;
	run(game, 0.1, { throttle: 1 });
	assert.ok(vehicle.speed > before * 0.95 && entity.position.x > 4.9, `${vehicle.speed} after ${before}`);
	game.physics.teleport(entity, [0, 0, 0]);
	assert.equal(vehicle.speed, 0);
	assert.ok(entity.position.length() < 0.05);
});

test('a ray under the car misses it, and one through its body hits it', LIMIT, async () => {
	const { game, entity } = await start('sport');
	assert.equal(struck(game.physics.raycast([5, 0.1, 0], [-1, 0, 0], 10)), null);
	assert.equal(struck(game.physics.raycast([5, 0.7, 0], [-1, 0, 0], 10)), entity.id);
});
