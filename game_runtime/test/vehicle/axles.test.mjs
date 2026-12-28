// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Cars that don't have four wheels.

import assert from 'node:assert/strict';
import test from 'node:test';

import * as THREE from 'three/webgpu';

import { REST } from '../../src/vehicle/fit.js';
import { LIMIT, near } from '../physics/helpers.mjs';
import { drive, kmh, model, run } from './helpers.mjs';

/** A lorry with a second rear axle. `names`: its wheels from the front, left before right. */
function lorry(names) {
	const root = model({ width: 2.5, height: 3, length: 7.5, radius: 0.5, names: names.slice(0, 4) });
	const rear = root.getObjectByName(names[2]);
	names.slice(4).forEach((name, i) => {
		const wheel = rear.clone();
		wheel.name = name;
		wheel.position.x = (i ? -1 : 1) * Math.abs(rear.position.x);
		wheel.position.z += 1.1;
		root.add(wheel);
	});
	return root;
}

/** A body and wheels at `[name, x, z]`. */
function frame(places, radius = 0.32) {
	const root = new THREE.Group();
	root.name = 'Car';
	const add = (name, geometry, x, y, z) => {
		const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial());
		mesh.name = name;
		mesh.position.set(x, y, z);
		root.add(mesh);
	};
	add('Frame', new THREE.BoxGeometry(places.length > 2 ? 1.2 : 0.4, 0.8, 2), 0, 0.8, 0);
	for (const [name, x, z] of places) add(name, new THREE.CylinderGeometry(radius, radius, 0.12, 24).rotateZ(Math.PI / 2), x, radius, z);
	return root;
}

/** Drive off and see which of `names` went round. */
async function turning(car, names, props) {
	const { game, vehicle, car: { up } } = await drive(props, { car });
	const before = new Map(names.map((name) => [name, car.getObjectByName(name).matrix.clone()]));
	run(game, 1.03, { throttle: 1 });
	game.frame(1 / 60);
	const turned = names.filter((name) => car.getObjectByName(name).matrix.elements.some((v, i) => Math.abs(v - before.get(name).elements[i]) > 0.01));
	assert.ok(kmh(vehicle) > 10, `${kmh(vehicle)} km/h`);
	assert.ok(up.y > 0.98, `it stays up: ${up.y}`);
	assert.deepEqual([game.errors, game.physics.warnings], [[], []]);
	return { turned, vehicle };
}

test('all six wheels of a lorry turn when the engine finds them, however they are named', LIMIT, async () => {
	for (const names of [
		['wheel_1', 'wheel_2', 'wheel_3', 'wheel_4', 'wheel_5', 'wheel_6'],
		['wheel_fl', 'wheel_fr', 'wheel_rl', 'wheel_rr', 'wheel_rl2', 'wheel_rr2'],
		['Wheel.FL', 'Wheel.FR', 'Wheel.RL', 'Wheel.RR', 'Wheel.5', 'Wheel.6'],
		['Wheel_FL', 'Wheel_FR', 'Wheel_ML', 'Wheel_MR', 'Wheel_RL', 'Wheel_RR'],
	]) {
		const { turned, vehicle } = await turning(lorry(names), names, { preset: 'truck', wheels: null });
		assert.deepEqual(turned, names);
		// The two rear axles hold it up as one, half-way between them.
		const [front, , rear] = vehicle.car.wheels;
		assert.ok(near(front.z - rear.z, 4.5 - 1.1 / 2), `${front.z} and ${rear.z}`);
	}
});

test('with only four named, the other two stand still', LIMIT, async () => {
	const names = ['wheel_1', 'wheel_2', 'wheel_3', 'wheel_4', 'wheel_5', 'wheel_6'];
	const { turned } = await turning(lorry(names), names, { preset: 'truck', wheels: { fl: 'wheel_1', fr: 'wheel_2', rl: 'wheel_3', rr: 'wheel_4' } });
	assert.deepEqual(turned, names.slice(0, 4));
});

test('a bike and a three-wheeler drive and stay up; their wheels turn when the engine finds them, not on `wheel_data`', LIMIT, async () => {
	const BIKE = [['wheel_front', 0, 0.7], ['wheel_rear', 0, -0.7]];
	const TRIKE = [['wheel_front', 0, 1], ['wheel_rl', 0.6, -0.8], ['wheel_rr', -0.6, -0.8]];
	for (const places of [BIKE, TRIKE]) {
		const names = places.map(([name]) => name);
		assert.deepEqual((await turning(frame(places), names, {})).turned, names);
		// What Python writes for one that is all one piece: four places to stand.
		const wheel_data = [[1, 1], [-1, 1], [1, -1], [-1, -1]].map(([side, end]) => ({ x: side * 0.4, y: 0.32, z: end * 0.7, radius: 0.32, front: end > 0 }));
		assert.deepEqual((await turning(frame(places), names, { wheel_data, size: { width: 0.9, height: 1.2, length: 2 } })).turned, []);
	}
});

/** Give each wheel a rim: under the tyre, or beside it in a group that has the tyre's name, as a tyre with two materials loads. */
function rims(car, names, how) {
	for (const name of names) {
		const tyre = car.getObjectByName(name);
		const { radius, height } = { radius: 0.25, height: 0.24 };
		const rim = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, height, 24).rotateZ(Math.PI / 2), new THREE.MeshBasicMaterial());
		rim.name = name.replace(/wheel/i, 'Rim');
		if (how === 'under') {
			tyre.add(rim);
			continue;
		}
		const group = new THREE.Group();
		group.name = name;
		group.position.copy(tyre.position);
		car.add(group);
		tyre.position.set(0, 0, 0);
		tyre.name = `Cylinder_${name.length}`;
		group.add(tyre, rim);
	}
	return car;
}

test('a rim goes round with its tyre, and the car stands on the tyre', LIMIT, async () => {
	const SIX = ['Wheel_1', 'Wheel_2', 'Wheel_3', 'Wheel_4', 'Wheel_5', 'Wheel_6'];
	const FOUR = ['part_wheel_fl', 'part_wheel_fr', 'part_wheel_rl', 'part_wheel_rr'];
	for (const how of ['under', 'beside']) {
		for (const [names, make, radius, preset] of [[SIX, () => lorry(SIX), 0.5, 'truck'], [SIX.slice(0, 4), () => model({ names: SIX.slice(0, 4) }), 0.33, 'sport'], [FOUR, () => model({ names: FOUR }), 0.33, 'sport']]) {
			const { turned, vehicle } = await turning(rims(make(), names, how), names, { preset });
			assert.deepEqual(turned, names, how);
			assert.ok(vehicle.car.wheels.every((w) => near(w.radius, radius, 0.005)), `${how}: ${vehicle.car.wheels.map((w) => w.radius)}`);
			assert.equal(vehicle.rig.parts.length, names.length, `${how}: a wheel's parts move as one`);
		}
	}
});

test('wheels in a group called after them are still wheels of their own, however the car is parked', LIMIT, async () => {
	for (const turnedBy of [0, Math.PI / 4]) {
		for (const [group, members] of [['Wheels', ['Wheel_1', 'Wheel_2', 'Wheel_3', 'Wheel_4']], ['Wheels_Front', ['Wheel_1', 'Wheel_2']]]) {
			const names = ['Wheel_1', 'Wheel_2', 'Wheel_3', 'Wheel_4'];
			const car = rims(model({ names }), names, 'under');
			const holder = new THREE.Group();
			holder.name = group;
			car.add(holder);
			for (const name of members) holder.add(car.getObjectByName(name));
			car.rotation.y = turnedBy;
			const { turned, vehicle } = await turning(car, names, {});
			assert.deepEqual(turned, names, `${group}, ${turnedBy}`);
			assert.ok(vehicle.car.wheels.every((w) => near(w.radius, 0.33, 0.005)), `${group}: ${vehicle.car.wheels.map((w) => w.radius)}`);
		}
	}
});

/** Hang nodes on pivots of their own, made where they are: `{ Steering_FL: ['Wheel_FL'] }`. */
function pivots(car, plan) {
	for (const [name, on] of Object.entries(plan)) {
		const pivot = new THREE.Group();
		pivot.name = name;
		pivot.position.copy(car.getObjectByName(on[0]).position);
		car.add(pivot);
		for (const child of on) pivot.attach(car.getObjectByName(child));
	}
	return car;
}

/** A disc as thick as a wheel is wide, so that only its name can tell it from one. */
function disc(car, name, x, y, z, radius = 0.32, width = 0.12) {
	const mesh = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, width, 24).rotateZ(Math.PI / 2), new THREE.MeshBasicMaterial());
	mesh.name = name;
	mesh.position.set(x, y, z);
	car.add(mesh);
	return mesh;
}
const places = (vehicle) => vehicle.car.wheels.map((w) => [w.x, w.y, w.z, w.radius].map((v) => Math.round(v * 1000) / 1000));

test('road wheels on steering pivots are found and turn', LIMIT, async () => {
	const BIKE = ['Wheel_Front', 'Wheel_Rear'];
	const bike = () => frame([['Wheel_Front', 0, 0.7], ['Wheel_Rear', 0, -0.7]]);
	const SIX = ['Wheel_1', 'Wheel_2', 'Wheel_3', 'Wheel_4', 'Wheel_5', 'Wheel_6'];
	const { vehicle: plain } = await turning(bike(), BIKE, {});
	for (const pivot of ['Steering', 'Steering_Front', 'Steering_Wheel_Pivot']) {
		const { turned, vehicle } = await turning(pivots(bike(), { [pivot]: ['Wheel_Front'] }), BIKE, {});
		assert.deepEqual(turned, BIKE, pivot);
		assert.deepEqual(places(vehicle), places(plain));
	}
	const { turned, vehicle } = await turning(pivots(lorry(SIX), { Steering_FL: ['Wheel_1'], Steering_FR: ['Wheel_2'] }), SIX, { preset: 'truck' });
	assert.deepEqual(turned, SIX);
	assert.equal(vehicle.rig.parts.length, 6);
	// A rim beside its tyre on the pivot goes round too.
	const car = bike();
	disc(car, 'Rim_Front', 0, 0.32, 0.7, 0.2);
	const all = [...BIKE, 'Rim_Front'];
	assert.deepEqual((await turning(pivots(car, { Steering_Front: ['Wheel_Front', 'Rim_Front'] }), all, {})).turned, all);
	const rims = ['Rim_Front', 'Rim_Rear'];
	assert.deepEqual((await turning(Object.assign(frame([[rims[0], 0, 0.7], [rims[1], 0, -0.7]]), { name: 'Steer_Bike' }), rims, {})).turned, rims, 'whatever the bike is called');
});

test('a steering wheel is no road wheel, even where one would stand', LIMIT, async () => {
	const names = ['wheel_front', 'wheel_rear'];
	const bike = () => frame([['wheel_front', 0, 0.7], ['wheel_rear', 0, -0.7]]);
	const { vehicle: plain } = await turning(bike(), names, {});
	for (const [holder, ...own] of [['Steering_Wheel', 'Steering_Wheel_Rim'], ['SteeringWheel', 'Rim', 'Hub'], ['Steering_Column', 'Rim']]) {
		const car = bike();
		for (const name of own) disc(car, name, 0, 0.32, 0);
		const { turned, vehicle } = await turning(pivots(car, { [holder]: own }), [...names, ...own], {});
		assert.deepEqual(turned, names, holder);
		assert.deepEqual(places(vehicle), places(plain), holder);
		assert.equal(vehicle.rig.parts.length, 2, holder);
	}
	const car = bike();
	const rim = disc(car, 'Rim', 0, 0.32, 0); // Two materials: a group with a part for each
	const group = new THREE.Group().add(rim.clone(), rim.clone());
	group.children.forEach((child, i) => (child.name = `Cube_${i}`));
	group.name = 'Rim';
	car.remove(rim);
	car.add(group);
	assert.equal((await turning(pivots(car, { Steering_Column: ['Rim'] }), names, {})).vehicle.rig.parts.length, 2);
});

test('a wheel cover goes round with the wheel it sits on, and is never a wheel', LIMIT, async () => {
	const names = ['wheel_front', 'wheel_rear'];
	const bike = () => frame([['wheel_front', 0, 0.7], ['wheel_rear', 0, -0.7]]);
	const { vehicle: plain } = await turning(bike(), names, {});
	const check = async (car, all, expected, props = {}) => {
		const { turned, vehicle } = await turning(car, all, props);
		assert.deepEqual(turned, expected);
		assert.deepEqual(places(vehicle), places(plain));
		return vehicle;
	};
	const add = (car) => {
		disc(car, 'Wheel_Cover_Front', 0.1, 0.32, 0.7, 0.3, 0.04);
		disc(car, 'Wheel_Cover_Top', 0, 0.5, -0.7, 0.3); // A mudguard: over the wheel, not on its axle
		disc(car, 'Wheel_Cover_3', 0, 0.32, 0); // Nothing under it
		return car;
	};
	const all = [...names, 'Wheel_Cover_Front', 'Wheel_Cover_Top', 'Wheel_Cover_3'];
	const vehicle = await check(add(bike()), all, all.slice(0, 3));
	await check(add(bike()), all, all.slice(0, 3), { wheels: { fl: 'wheel_front', rl: 'wheel_rear' } });
	// In a group with a wheel that has another name, and under its wheel.
	for (const holder of ['Wheel_1', 'Wheels_1']) {
		const car = frame([['Cylinder', 0, 0.7], ['wheel_rear', 0, -0.7]]);
		disc(car, 'Wheel_Cover_1', 0.1, 0.32, 0.7, 0.3, 0.04);
		await check(pivots(car, { [holder]: ['Cylinder', 'Wheel_Cover_1'] }), [holder, 'wheel_rear'], [holder, 'wheel_rear']);
	}
	const under = add(bike());
	under.getObjectByName('wheel_front').attach(under.getObjectByName('Wheel_Cover_Front'));
	assert.equal((await check(under, names, names)).rig.parts.length, 2);
	// A copy made while it drives starts with its cover back in place.
	const copy = vehicle.entity.object3d.clone();
	copy.position.set(0, 0, 0);
	copy.quaternion.identity();
	const rest = (car) => car.getObjectByName('Wheel_Cover_Front').userData[REST];
	assert.deepEqual(rest((await check(copy, all, all.slice(0, 3))).entity.object3d), rest(vehicle.entity.object3d));
	// On a car it is the wheel on its own side.
	const car = model();
	for (const corner of ['fl', 'fr', 'rl', 'rr']) {
		const { x, y, z } = car.getObjectByName(`part_wheel_${corner}`).position;
		disc(car, `Wheel_Cover_${corner}`, x * 1.15, y, z, 0.3, 0.04);
	}
	const { rig } = (await drive({}, { car })).vehicle;
	assert.deepEqual(rig.parts.filter(({ node }) => node.name.includes('Cover')).map(({ node, wheel }) => [node.name.slice(-2), wheel]), [['fl', 0], ['fr', 1], ['rl', 2], ['rr', 3]]);
});

test('covers on a lorry\'s six wheels are not six more, beside their wheels or under them', LIMIT, async () => {
	const SIX = ['Wheel_1', 'Wheel_2', 'Wheel_3', 'Wheel_4', 'Wheel_5', 'Wheel_6'];
	const covers = SIX.map((name) => name.replace('_', '_Cover_'));
	const { vehicle: plain } = await turning(lorry(SIX), SIX, { preset: 'truck', wheels: null });
	for (const under of [false, true]) {
		const car = lorry(SIX);
		SIX.forEach((name, i) => {
			const wheel = car.getObjectByName(name);
			const { x, y, z } = wheel.position;
			const cover = disc(car, covers[i], x + Math.sign(x) * 0.13, y, z, 0.45, 0.04); // The tyre is 0.22 wide
			if (under) wheel.attach(cover);
		});
		const { turned, vehicle } = await turning(car, [...SIX, ...covers], { preset: 'truck', wheels: null });
		assert.deepEqual(turned, under ? SIX : [...SIX, ...covers]); // Under its wheel a cover's own matrix stays
		vehicle.car.wheels.forEach((w, i) => {
			const was = plain.car.wheels[i];
			assert.ok(near(w.radius, was.radius) && near(w.y, was.y) && near(w.z, was.z) && near(w.x, was.x, 0.03), `${under}, ${w.key}`);
		});
		assert.equal(vehicle.rig.parts.length, under ? 6 : 12);
	}
});
