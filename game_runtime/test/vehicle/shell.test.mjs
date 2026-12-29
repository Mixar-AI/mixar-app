// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The solid part of a car is where the car is, whether the engine measures the model or is told its `size`.

import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three/webgpu';

import { GROUND, LIMIT, near } from '../physics/helpers.mjs';
import { PRESETS } from '../../src/vehicle/tune.js';
import { drive, model, run } from './helpers.mjs';

/** Boxes `[left, bottom, back]` to `[right, top, front]` in metres, wheels at `[aside, along]`. */
const CARS = {
	sedan: { body: [[-0.9, 0.3, -2.1], [0.9, 1.4, 2.1]], wheels: [0.78, 1.3, -1.25], radius: 0.33 },
	truck: { body: [[-0.95, 1, -2.3], [0.95, 2.6, 2.3]], wheels: [1, 1.5, -1.5], radius: 0.7, preset: 'truck' },
	longNose: { body: [[-0.9, 0.3, -1.8], [0.9, 1.4, 3]], wheels: [0.78, 1.3, -1.25], radius: 0.33 },
	longTail: { body: [[-0.9, 0.4, -5], [0.9, 2.2, 1.9]], wheels: [0.78, 1.3, -1.25], radius: 0.4 },
};
const KEYS = ['fl', 'fr', 'rl', 'rr'];

/** The model and its component: wheels as nodes and nothing told, or one piece with `wheel_data` and `size`. */
function make(kind, whole) {
	const { body: [low, high], wheels: [aside, front, rear], radius, preset = 'sport' } = CARS[kind];
	const root = new THREE.Group();
	root.name = 'Car';
	const add = (name, geometry, position) => {
		const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial());
		mesh.name = name;
		mesh.position.set(...position);
		root.add(mesh);
	};
	add('Body', new THREE.BoxGeometry(...high.map((top, i) => top - low[i])), high.map((top, i) => (top + low[i]) / 2));
	const places = KEYS.map((key) => ({ x: key[1] === 'l' ? aside : -aside, y: radius, z: key[0] === 'f' ? front : rear, radius, front: key[0] === 'f' }));
	places.forEach(({ x, y, z }, i) => add(whole ? `Piece${i}` : `wheel_${KEYS[i]}`, new THREE.CylinderGeometry(radius, radius, 0.22, 24).rotateZ(Math.PI / 2), [x, y, z]));
	const told = { wheel_data: places, size: { width: high[0] - low[0], height: high[1], length: high[2] - low[2] } };
	return { car: root, props: { preset, ...(whole ? told : { size: null }) } };
}

const setUp = async (kind, whole, more = []) => {
	const { car, props } = make(kind, whole);
	return { ...(await drive(props, { car, more })), body: car.getObjectByName('Body') };
};
const bounds = (mesh) => {
	mesh.updateWorldMatrix(true, false);
	return new THREE.Box3().setFromObject(mesh);
};

/** What Rapier has, in the world: the solid colliders as one box, and the one only sensors notice. */
function colliders({ physics }, entity) {
	const out = { solid: new THREE.Box3(), noticed: new THREE.Box3() };
	for (const handle of physics.records.get(entity).handles) {
		const collider = physics.world.getCollider(handle);
		const { x, y, z } = collider.translation();
		const { halfExtents: half, borderRadius: edge = 0 } = collider.shape;
		const box = new THREE.Box3().setFromCenterAndSize(new THREE.Vector3(x, y, z), new THREE.Vector3(half.x + edge, half.y + edge, half.z + edge).multiplyScalar(2));
		(physics.partOf(handle).probe ? out.noticed : out.solid).union(box);
	}
	return out;
}

const each = async (check) => {
	for (const kind of Object.keys(CARS)) for (const whole of [false, true]) await check(kind, whole, `${kind}, ${whole ? 'one piece, told its size' : 'wheels found, measured'}`);
};

test('the solid shell spans the body, and sensors notice it from the road to the roof', LIMIT, async () => {
	await each(async (kind, whole, name) => {
		const { game, entity, body, car } = await setUp(kind, whole);
		const real = bounds(body);
		const { solid, noticed } = colliders(game, entity);
		const said = `${name}: solid ${JSON.stringify(solid)}, body ${JSON.stringify(real)}`;
		const length = real.max.z - real.min.z;
		// It's a little inside at both ends and under the roof, never outside, and starts by the floor of the body, clear of kerbs.
		assert.ok(solid.max.z <= real.max.z + 0.01 && real.max.z - solid.max.z < length * 0.03, said);
		assert.ok(solid.min.z >= real.min.z - 0.01 && solid.min.z - real.min.z < length * 0.03, said);
		assert.ok(solid.max.y <= real.max.y + 0.02 && real.max.y - solid.max.y < 0.1, said);
		assert.ok(solid.min.y < real.min.y + 0.15 && solid.min.y > 0.2, said);
		assert.ok(near(noticed.max.y, real.max.y, 0.03) && near(noticed.min.y, 0, 0.03), `${name}: noticed ${JSON.stringify(noticed)}`);
		assert.ok(near(noticed.max.z, real.max.z, 0.03) && near(noticed.min.z, real.min.z, 0.03), `${name}: noticed ${JSON.stringify(noticed)}`);
		assert.ok(near(car.size.height, CARS[kind].body[1][1], 0.01), `${name}: ${car.size.height} m high`);
		assert.deepEqual([game.errors, game.physics.warnings], [[], []]);
	});
});

test('measured or told, it is the same car: centre of mass, size and place', LIMIT, async () => {
	for (const kind of Object.keys(CARS)) {
		const [measured, told] = [await setUp(kind, false), await setUp(kind, true)];
		assert.ok(near(measured.car.tune.comHeight, told.car.tune.comHeight, 0.005), `${kind}: ${measured.car.tune.comHeight} and ${told.car.tune.comHeight}`);
		for (const side of ['width', 'height', 'length']) assert.ok(near(measured.car.size[side], told.car.size[side], 0.01), `${kind} ${side}: ${measured.car.size[side]} and ${told.car.size[side]}`);
		assert.ok(near(measured.vehicle.pose().position.z, told.vehicle.pose().position.z, 0.02), kind);
		for (const { car } of [measured, told]) assert.ok(car.tune.comHeight < CARS[kind].body[1][1] * 0.6, `${kind}: its weight is low`);
	}
	const { car } = await setUp('truck', false);
	assert.ok(car.tune.comHeight > 0.6, `a car this tall carries its weight higher: ${car.tune.comHeight}`);
});

test('a lifted truck stops at a beam a sedan drives under, and touches a sensor at 2.2 m', LIMIT, async () => {
	const beam = { id: 'Beam', primitive: { shape: 'box', size: [10, 0.7, 1] }, transform: { position: [0, 2.05, 15.5] }, components: { body: {} } };
	const coin = { id: 'Coin', transform: { position: [0, 2.2, 12] }, components: { body: { sensor: true, size: [0.4, 0.4, 0.4] } } };
	for (const kind of ['truck', 'sedan']) {
		for (const whole of [false, true]) {
			const { game, body } = await setUp(kind, whole, [beam, coin]);
			const touched = [];
			game.on('trigger_enter', ({ entity }) => touched.push(entity.id));
			let nose = 0;
			run(game, 6, { throttle: 0.4 }, () => (nose = Math.max(nose, bounds(body).max.z)) > 0);
			if (kind === 'truck') assert.ok(nose > 14.5 && nose < 15.25, `truck, ${whole}: its nose got to ${nose}, the beam is at 15`);
			else assert.ok(nose > 25, `sedan, ${whole}: its nose got to ${nose}`);
			assert.deepEqual(touched, kind === 'truck' ? ['Coin'] : [], `${kind}, ${whole}`);
		}
	}
});

test('a long nose or a long tail stops at a wall, not inside it', LIMIT, async () => {
	const wall = (z) => ({ id: 'Wall', primitive: { shape: 'box', size: [10, 3, 1] }, transform: { position: [0, 1.5, z + Math.sign(z) / 2] }, components: { body: {} } });
	for (const whole of [false, true]) {
		const ahead = await setUp('longNose', whole, [wall(20)]);
		let nose = 0;
		run(ahead.game, 6, { throttle: 0.4 }, () => (nose = Math.max(nose, bounds(ahead.body).max.z)) > 0);
		assert.ok(nose > 19.5 && nose < 20.25, `nose at ${nose}, wall at 20`);
		const back = await setUp('longTail', whole, [wall(-15)]);
		let tail = 0;
		run(back.game, 6, { brake: 0.5 }, () => (tail = Math.min(tail, bounds(back.body).min.z)) < 0);
		assert.ok(tail < -14.5 && tail > -15.3, `tail at ${tail}, wall at -15`);
	}
});

test('a part of `size` that is not given is measured', LIMIT, async () => {
	const { car, props } = make('truck', true);
	const { car: { size } } = await drive({ ...props, size: { width: 1.5 } }, { car, ground: GROUND });
	assert.ok(size.width === 1.5 && near(size.height, 2.6, 0.01) && near(size.length, 4.6, 0.01), JSON.stringify(size));
});

const LORRY = { width: 2.5, height: 3, length: 7.5, radius: 0.5 };
/** Its solid parts as Rapier has them: `[half width, half height, half length, up, along]` in the car's own frame. */
const solids = ({ game, entity }) => {
	const { handles } = game.physics.records.get(entity);
	return handles.filter((handle) => !game.physics.partOf(handle).probe).map((handle) => {
		const { halfExtents: half, borderRadius: edge = 0 } = game.physics.world.getCollider(handle).shape;
		const { position } = game.physics.partOf(handle);
		return [half.x + edge, half.y + edge, half.z + edge, position.y, position.z].map((value) => Math.round(value * 1000) / 1000);
	});
};

test('a box truck\'s top corners stop at a beam, front and back, where a "car" shell lets them through', LIMIT, async () => {
	const beam = (z) => ({ id: 'Beam', primitive: { shape: 'box', size: [12, 1, 1] }, transform: { position: [0, 2.9, z] }, components: { body: {} } }); // From 2.4 m up, 3 m high
	for (const [shell, least, most] of [[null, 19.7, 20.4], ['box', 19.7, 20.4], ['car', 22, 23.5]]) {
		for (const way of [1, -1]) {
			const set = await drive({ preset: 'truck', shell }, { car: model(LORRY), more: [beam(way * 20.5)] });
			const body = set.entity.object3d.getObjectByName('Body');
			let reached = 0;
			run(set.game, 14, way > 0 ? { throttle: 0.5 } : { brake: 0.6 }, () => {
				const { min, max } = bounds(body);
				return (reached = Math.max(reached, way > 0 ? max.z : -min.z)) > 0;
			});
			assert.ok(reached > least && reached < most, `${shell}, ${way > 0 ? 'its nose' : 'its tail'} got to ${reached}, the beam is at 20`);
			assert.ok(set.car.up.y > 0.95, `${shell}: it stays up`);
		}
	}
});

test('a "box" is one box as big as the car, and a "car" the floorpan and cabin it always was', LIMIT, async () => {
	const set = (props, shape) => drive(props, { car: model(shape) });
	assert.deepEqual(solids(await set({ preset: 'truck' }, LORRY)), [[1.25, 1.188, 3.75, 1.813, 0]]);
	assert.deepEqual(solids(await set({ preset: 'truck', shell: 'car' }, LORRY)), [[1.175, 0.708, 3.6, 1.333, 0], [1, 0.432, 1.65, 2.472, -0.3]]);
	assert.deepEqual(solids(await set({})), [[0.846, 0.27, 2.016, 0.682, 0], [0.72, 0.202, 0.924, 1.154, -0.168]]);
	assert.equal(solids(await set({ shell: 'box' })).length, 1);
});

test('only the truck is a "box" unless told, and a shell there is none of says so', LIMIT, async () => {
	for (const preset of Object.keys(PRESETS)) {
		const { car, game } = await drive({ preset });
		assert.equal(car.shell, preset === 'truck' ? 'box' : 'car', preset);
		assert.deepEqual(game.physics.warnings, []);
	}
	const { car, game } = await drive({ preset: 'truck', shell: 'bus' });
	assert.equal(car.shell, 'box');
	assert.deepEqual(game.physics.warnings, ['"Car": there is no vehicle shell "bus", so it is a "box" (car, box)']);
});

test('the shell changes nothing about how it drives, and a box rights itself off its side and its roof', LIMIT, async () => {
	const places = [];
	for (const shell of ['car', 'box']) {
		const { game, entity } = await drive({ preset: 'truck', shell }, { car: model(LORRY) });
		run(game, 8, (t) => ({ throttle: 1, steer: Math.sin(t) }));
		places.push(entity.position.toArray());
	}
	assert.deepEqual(places[0], places[1]);
	for (const [angle, across, up] of [[Math.PI / 2, 1.5, 1.3], [-Math.PI / 2, -1.5, 1.3], [Math.PI, 0, 3.05]]) {
		const { game, car, vehicle } = await drive({ preset: 'truck' }, { car: model(LORRY) });
		const { rigid } = vehicle.record;
		rigid.setTranslation({ x: across, y: up, z: 0 }, true);
		rigid.setRotation({ x: 0, y: 0, z: Math.sin(angle / 2), w: Math.cos(angle / 2) }, true);
		run(game, 0.3, {});
		assert.ok(car.up.y < 0.2, `it lies there: ${car.up.y}`);
		run(game, 7, {});
		assert.ok(car.up.y > 0.98 && car.wheelsOnGround === 4, `${angle}: ${car.up.y}`);
	}
});
