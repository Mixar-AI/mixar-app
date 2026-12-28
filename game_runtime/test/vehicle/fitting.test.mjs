// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';

import * as THREE from 'three/webgpu';

import { coverName, wheelName } from '../../src/vehicle/names.js';
import { PRESETS } from '../../src/vehicle/tune.js';
import { LIMIT, land, near } from '../physics/helpers.mjs';
import { DIRECTIONS, drive, kmh, model, nose, run } from './helpers.mjs';

test('wheels are known by the names people give them', () => {
	const corners = {
		part_wheel_fl: 'fl', part_wheel_rr: 'rr', wheel_fr: 'fr', 'Wheel.RL': 'rl', 'Wheel.FL.001': 'fl', WheelFrontL: 'fl', WheelFrontR: 'fr', WheelRearL: 'rl', WheelRearR: 'rr',
		'Front Left Tyre': 'fl', front_right_wheel: 'fr', RearLeftWheel: 'rl', 'wheel back right': 'rr', WHEEL_BL: 'rl', wheelFL: 'fl', wheel_f_l: 'fl', wheel_r_l: 'rl', wheel_r_r: 'rr', frontleftwheel: 'fl', Tire_LF: 'fl',
	};
	for (const [name, corner] of Object.entries(corners)) assert.deepEqual(wheelName(name), { corner }, name);
	for (const name of ['Wheel', 'Wheel.003', 'tire2', 'wheels', 'Axle_2_Wheel', 'Wheelbarrow_Wheel']) assert.deepEqual(wheelName(name), { corner: null }, name);
	for (const name of ['Body', 'SteeringWheel', 'steering_wheel', 'wheel_arch_fl', 'WheelWell_L', 'spare_wheel', 'Window_fl', 'Wheelhouse', 'Wheel_Axle_F', 'Wheel_Caliper_FL', 'Caliper_Wheel_FL', 'Wheelchair', 'Wheelbarrow']) assert.equal(wheelName(name), null, name);
	for (const [name, corner] of [['Axle_F_Wheel_L', 'fl'], ['Wheelchair_Wheel_RR', 'rr']]) assert.deepEqual(wheelName(name), { corner }, name);
	for (const name of ['Wheel_Cover_FL', 'WheelCover', 'tyre_covers.001']) assert.ok(coverName(name) && !wheelName(name), name);
	for (const name of ['Engine_Cover', 'Spare_Wheel_Cover', 'SteeringWheelCover', 'Wheel_FL']) assert.ok(!coverName(name), name);
});

/** Drives forward and reports how far it went along its own nose, and to the side. */
async function goes(props, options, seconds = 3) {
	const set = await drive(props, options);
	const from = set.entity.position.clone();
	const ahead = nose(set.entity, options.nose || '+z').setY(0).normalize();
	run(set.game, seconds, { throttle: 1 });
	const moved = set.entity.position.clone().sub(from);
	const along = moved.dot(ahead);
	return { ...set, along, aside: moved.clone().addScaledVector(ahead, -along).length() };
}

for (const forward of Object.keys(DIRECTIONS)) {
	test(`a car modelled facing ${forward} drives along its own nose, wheels rolling the right way`, LIMIT, async () => {
		const { along, aside, car, game, entity } = await goes({ forward, preset: 'arcade' }, { car: model({ forward }), nose: forward });
		assert.ok(along > 15 && aside < 0.5, `${along} along, ${aside} aside`);
		assert.deepEqual(game.physics.warnings, []);
		assert.ok(car.wheels.every((w) => w.spin > 0));
		// A mark on the top of the tyre should move the way the car goes.
		const wheel = entity.object3d.getObjectByName('part_wheel_rl');
		const spot = () => {
			entity.object3d.updateMatrixWorld(true);
			return new THREE.Vector3(...(DIRECTIONS[forward][0] ? [0, 0.3, 0] : [0, 0.3, 0])).applyMatrix4(wheel.matrixWorld);
		};
		const middle = () => new THREE.Vector3().applyMatrix4(wheel.matrixWorld);
		const w = car.wheels.find((one) => one.key === 'rl');
		w.angle = 0;
		w.spin = 0;
		game.find('Car').get('vehicle').rig.update(1, 1, 1 / 120);
		const top = spot().sub(middle());
		w.angle = 0.3;
		game.find('Car').get('vehicle').rig.update(1, 1, 1 / 120);
		const later = spot().sub(middle());
		assert.ok(later.sub(top).dot(nose(entity, forward)) > 0.05, 'rolls backwards');
	});
}

test('front wheels named at the other end win over `forward`, with a warning', LIMIT, async () => {
	const { game, along, vehicle } = await goes({ preset: 'arcade' }, { car: model({ forward: '-x' }), nose: '-x' });
	assert.ok(along > 15, `${along}`);
	assert.equal(vehicle.props.forward, '-x', 'and the camera is told');
	assert.match(game.physics.warnings.join(), /drives -x/);
});

test('wheels named in `wheels`, numbered or beside the car are found', LIMIT, async () => {
	const plain = ['a', 'b', 'c', 'd'];
	const named = await drive({ wheels: { fl: 'a', fr: 'b', rl: 'c', rr: 'd' } }, { car: model({ names: plain }) });
	assert.equal(named.vehicle.rig.parts.length, 4);
	assert.deepEqual(named.game.physics.warnings, []);

	const numbered = await drive({}, { car: model({ names: ['Wheel', 'Wheel.001', 'Wheel.002', 'Wheel.003'] }) });
	assert.equal(numbered.vehicle.rig.parts.length, 4);
	assert.ok(numbered.car.wheels.every((w) => near(w.radius, 0.33) && near(Math.abs(w.x), 0.774) && near(Math.abs(w.z), 1.26)));

	const wrong = await drive({ wheels: { fl: 'nope' } }, { car: model() });
	assert.match(wrong.game.physics.warnings.join(), /no wheel called "nope"/);
	assert.equal(wrong.vehicle.rig.parts.length, 4, 'falls back to what the names say');
});

test('a one-piece car drives from `wheel_data` and `size`, whichever axes the data is in', LIMIT, async () => {
	const corners = [[1, 1], [-1, 1], [1, -1], [-1, -1]];
	const own = corners.map(([side, end]) => ({ x: side * 0.77, y: 0.33, z: end * 1.26, radius: 0.33, front: end > 0 }));
	const size = { width: 1.8, height: 1.4, length: 4.2 };
	const plain = await goes({ wheel_data: own, size, preset: 'arcade' }, { car: model({ wheels: false }) });
	assert.ok(plain.along > 15 && plain.aside < 0.5);
	assert.equal(plain.vehicle.rig.parts.length, 0);
	assert.deepEqual(plain.game.physics.warnings, []);
	// Facing -x, in the entity's own axes: the front is at -x and the left at +z.
	const turned = corners.map(([side, end]) => ({ x: -end * 1.26, y: 0.33, z: side * 0.77, radius: 0.33, front: end > 0 }));
	for (const data of [turned, own]) {
		const { along, aside, car } = await goes({ wheel_data: data, size, forward: '-x', preset: 'arcade' }, { car: model({ wheels: false, forward: '-x' }), nose: '-x' });
		assert.ok(along > 15 && aside < 0.5, `${along} along, ${aside} aside`);
		assert.ok(car.wheels.every((w) => near(Math.abs(w.x), 0.77) && near(Math.abs(w.z), 1.26)), JSON.stringify(car.wheels.map((w) => [w.x, w.z])));
	}
});

test('with no wheels and no data it guesses, says so, and still drives', LIMIT, async () => {
	const { along, game } = await goes({ preset: 'arcade' }, { car: model({ wheels: false }) });
	assert.ok(along > 15);
	assert.match(game.physics.warnings.join(), /guessed/);
});

test('an origin in the wrong place, a scale, a turn and a parent make no difference to how it drives', LIMIT, async () => {
	const reference = await goes({}, { car: model() });
	const off = await goes({}, { car: model({ origin: [0.6, 0.9, -1.5] }) }); // At y = 0, so its wheels start underground
	assert.ok(near(off.along, reference.along, 0.3), `${off.along} against ${reference.along}`);
	assert.ok(off.aside < 0.5 && near(off.entity.position.y, 0.9, 0.05), `origin rides at ${off.entity.position.y}`);

	const tiny = model({ width: 180, height: 140, length: 420, radius: 33 });
	tiny.scale.setScalar(0.01);
	const scaled = await goes({}, { car: tiny });
	assert.ok(near(scaled.along, reference.along, 0.3), `${scaled.along} against ${reference.along}`);
	assert.ok(near(scaled.car.wheels[0].radius, 0.33) && near(scaled.car.size.length, 4.2));

	const parked = model();
	parked.position.set(4, 0.5, 3);
	parked.rotation.y = 0.7;
	const holder = new THREE.Group();
	holder.position.set(10, 0, -5);
	holder.rotation.y = -1.9;
	holder.add(parked);
	const inside = await drive({}, { car: parked, prepare: (game) => game.scene.add(holder) });
	assert.ok(near(inside.car.size.width, reference.car.size.width, 0.03), `measured ${inside.car.size.width} wide at an angle`);
	const heading = inside.vehicle.pose().yaw;
	const from = parked.getWorldPosition(new THREE.Vector3());
	run(inside.game, 3, { throttle: 1 });
	const moved = parked.getWorldPosition(new THREE.Vector3()).sub(from);
	assert.ok(near(Math.atan2(moved.x, moved.z), heading, 0.05) && near(moved.length(), reference.along, 0.5), `${moved.toArray()}`);
	assert.ok(near(Math.atan2(Math.sin(heading - (0.7 - 1.9)), Math.cos(heading - (0.7 - 1.9))), 0, 0.02));
});

test('a model lying down in its file (z up, turned by its node) drives upright', LIMIT, async () => {
	const group = new THREE.Group();
	group.name = 'Car';
	const inner = model({ forward: '+z' });
	for (const child of [...inner.children]) {
		child.updateMatrix();
		child.applyMatrix4(new THREE.Matrix4().makeRotationX(Math.PI / 2)); // y up, +z ahead -> z up, -y ahead
		group.add(child);
	}
	group.rotation.x = -Math.PI / 2;
	const { game, entity, car } = await drive({ preset: 'arcade' }, { car: group });
	assert.ok(near(car.size.height, 1.4, 0.05) && near(car.size.length, 4.2, 0.05), JSON.stringify(car.size));
	const from = entity.position.clone();
	run(game, 3, { throttle: 1 });
	assert.ok(entity.position.z - from.z > 15, `moved ${entity.position.clone().sub(from).toArray()}`);
	assert.ok(car.up.y > 0.99);
});

test('tall, narrow and tiny-wheeled models do not roll over in ordinary driving, on any preset', LIMIT, async () => {
	const shapes = {
		'tall van': { width: 1.7, height: 2.4, length: 4.4, radius: 0.32 },
		'toy car': { width: 1, height: 1.2, length: 1.6, radius: 0.25 },
		'monster truck': { width: 2.4, height: 3, length: 4.6, radius: 0.8 },
		'tiny wheels': { width: 1.8, height: 1.6, length: 4.2, radius: 0.12 },
	};
	for (const [name, shape] of Object.entries(shapes)) {
		for (const preset of Object.keys(PRESETS)) {
			const { game, car, vehicle } = await drive({ preset }, { car: model(shape) });
			assert.ok(Math.abs(car.position.y) < 0.03 && car.wheelsOnGround === 4, `${name}, ${preset}: rests at ${car.position.y}`);
			run(game, 4, { throttle: 1 });
			assert.ok(kmh(vehicle) > 25, `${name}, ${preset}: ${kmh(vehicle)} km/h after 4 s`);
			let lowest = 1;
			run(game, 6, (t) => ({ throttle: 0.6, steer: Math.floor(t / 1) % 2 ? 1 : -1 }), () => (lowest = Math.min(lowest, car.up.y)) > 0);
			assert.ok(lowest > 0.9, `${name}, ${preset}: leant to up.y ${lowest}`);
			assert.deepEqual(game.errors, []);
		}
	}
});

test('it drives over hilly terrain, whichever way its triangles face', LIMIT, async () => {
	for (const flipped of [false, true]) {
		const hills = land(240, 80, (x, z) => 1.2 * Math.sin(x / 14) * Math.cos(z / 17), flipped);
		const ground = { id: 'Land', node: 'Land', components: { body: { shape: 'mesh', surface: 'grass' } } };
		const parked = model();
		parked.position.y = 0.3;
		const { game, entity, car, vehicle } = await drive({ preset: 'arcade' }, { car: parked, ground, nodes: [['Land', hills]] });
		assert.equal(car.wheels[0].surface, 'grass');
		run(game, 8, (t) => ({ throttle: kmh(vehicle) < 50 ? 1 : 0, steer: 0.35 * Math.sin(t) }));
		const { x, y, z } = entity.position;
		assert.ok(Math.abs(y - 1.2 * Math.sin(x / 14) * Math.cos(z / 17)) < 0.6, `at ${[x, y, z]} with flipped ${flipped}`);
		assert.ok(car.up.y > 0.8 && Math.hypot(x, z) > 40, `at ${[x, y, z]}`);
	}
});

test('two cars, a spawned one and a destroyed one keep out of each other\'s way', LIMIT, async () => {
	const { game, entity } = await drive({}, { car: model(), prepare: null });
	const copy = game.spawn(entity.id, { position: [6, 0, 0] });
	await new Promise((resolve) => setTimeout(resolve, 5));
	const other = copy.get('vehicle');
	assert.ok(other && other.car, 'the copy has a car of its own');
	run(game, 0.5, {});
	assert.ok(near(other.car.wheels[0].radius, 0.33) && other.rig.parts.length === 4);
	other.setInput({ brake: 1 });
	run(game, 2, {});
	assert.ok(copy.position.z < -1 && Math.abs(entity.position.z) < 0.1, `${copy.position.z}, ${entity.position.z}`);
	const bodies = game.physics.world.bodies.len();
	game.destroy(copy);
	run(game, 0.1, { throttle: 1 });
	assert.equal(game.physics.world.bodies.len(), bodies - 1);
	assert.deepEqual(game.errors, []);
});

test('it picks up a low coin that passes between its wheels, and knocks a crate over', LIMIT, async () => {
	const coin = { id: 'Coin', primitive: { shape: 'sphere', size: [0.3, 0.3, 0.3] }, transform: { position: [0, 0.15, 12] }, components: { body: { type: 'static', sensor: true, shape: 'sphere' } } };
	const crate = { id: 'Crate', primitive: { shape: 'box', size: [1, 1, 1] }, transform: { position: [0, 0.5, 24] }, components: { body: { type: 'dynamic', mass: 40 } } };
	const { game, entity } = await drive({ preset: 'arcade' }, { car: model(), more: [coin, crate] });
	const entered = [];
	const hits = [];
	game.find('Coin').on('trigger_enter', (event) => entered.push(event.other.id));
	entity.on('collision', (event) => event.other.id === 'Crate' && hits.push(event.impulse));
	run(game, 4, { throttle: 1 });
	assert.deepEqual(entered, ['Car']);
	assert.ok(hits.length > 0 && hits[0] > 50, `hit with ${hits}`);
	assert.ok(game.find('Crate').position.z > 26);
});

test('a `tune` that makes no sense is left out and named, and the car still drives', LIMIT, async () => {
	const { game, vehicle, car } = await drive({ tune: { grip: 3, hertz: 2, mass: '900', torqueCurve: [1, 2], gears: [3, 2], torque: 500, lock: null } });
	assert.deepEqual(car.tune.hertz, [1.9, 1.8]);
	assert.deepEqual([car.tune.mass, car.tune.torque, car.tune.lock, car.tune.gears], [1300, 500, 0.6, [3, 2]]);
	const { warnings } = game.physics;
	assert.equal(warnings.length, 4, warnings.join('\n'));
	for (const [i, said] of [/no "grip" to tune \(mass, comHeight/, /tune "hertz" is 2, which is not like \[1.9,1.75\]/, /tune "mass" is "900"/, /tune "torqueCurve"/].entries()) assert.match(warnings[i], said);
	run(game, 2, { throttle: 1 });
	assert.ok(kmh(vehicle) > 50, `${kmh(vehicle)} km/h`);
});
