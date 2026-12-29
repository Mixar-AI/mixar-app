// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Component } from '../../src/core/component.js';
import { install } from '../../src/physics/index.js';
import { GROUND, LIMIT, land, near, play, struck } from './helpers.mjs';

const installs = [install];
const CRATE = (position, body = {}, rest = {}) => ({ id: 'Crate', primitive: { shape: 'box' }, transform: { position }, components: { body: { type: 'dynamic', ...body } }, ...rest });

function assertClose(actual, expected, tolerance, what) {
	assert.ok(near(actual, expected, tolerance), `${what}: ${actual}, expected ${expected} ± ${tolerance}`);
}

test('a dynamic box falls and rests on a box, a plane and a mesh, whichever way the mesh faces', LIMIT, async () => {
	const grounds = {
		box: { ground: { id: 'Ground', primitive: { shape: 'box', size: [20, 2, 20] }, transform: { position: [0, -1, 0] }, components: { body: {} } } },
		plane: { ground: GROUND },
		mesh: { ground: { id: 'Ground', node: 'Land', components: { body: {} } }, node: land(20, 10) },
		flipped: { ground: { id: 'Ground', node: 'Land', components: { body: {} } }, node: land(20, 10, () => 0, true) },
	};
	for (const [name, { ground, node }] of Object.entries(grounds)) {
		const nodes = new Map(node ? [['Land', node]] : []);
		const game = await play([ground, CRATE([0.3, 3, 0.2])], { installs, nodes });
		game.step(24);
		// 0.2 s of falling: half of g t squared, with nothing drawn yet and still true on the object.
		assertClose(game.find('Crate').position.y, 3 - 0.5 * 9.81 * 0.04, 0.02, `${name}: falling`);
		game.step(360);
		assertClose(game.find('Crate').position.y, 0.5, 0.01, `${name}: at rest`);
		assert.deepEqual(game.errors, []);
		assert.deepEqual(game.physics.warnings, []);
		game.dispose();
	}
});

test('a box slides across a mesh without catching on its triangles, facing up or down', LIMIT, async () => {
	for (const flipped of [false, true]) {
		const game = await play([
			{ id: 'Ground', node: 'Land', components: { body: { friction: 0 } } },
			CRATE([-8, 0.5, 0.3], { friction: 0 }),
		], { installs, nodes: new Map([['Land', land(40, 20, () => 0, flipped)]]) });
		game.step(60);
		game.physics.setVelocity(game.find('Crate'), [4, 0, 0]);
		game.step(360);
		assertClose(game.find('Crate').position.x, 4, 0.05, 'slid 12 m');
		assertClose(game.find('Crate').position.y, 0.5, 0.01, 'never hopped');
	}
});

test('colliders follow a rotated, scaled, parented and mirrored mesh', LIMIT, async () => {
	// A 2 x 1 x 1 slab, turned 90 degrees about Y under a parent scaled by 2: 2 m along x, 4 m along z, its top at y = 6.
	const root = new THREE.Group();
	root.scale.setScalar(2);
	root.position.set(10, 0, 0);
	const slab = new THREE.Mesh(new THREE.BoxGeometry(2, 1, 1), new THREE.MeshBasicMaterial());
	slab.rotation.y = Math.PI / 2;
	slab.position.set(0, 2.5, 0);
	slab.scale.x = -1;
	root.add(slab);
	for (const collider of ['auto', 'hull', 'box']) {
		const game = await play([{ id: 'Slab', node: 'Slab', components: { body: { collider } } }], { installs, nodes: new Map([['Root', root], ['Slab', slab]]) });
		const down = (x, z) => game.physics.raycast([x, 20, z], [0, -1, 0], 50);
		assertClose(down(10, 0).distance, 14, 1e-3, `${collider}: top`);
		assert.equal(down(10, 0).entity.id, 'Slab');
		assert.ok(down(10.9, 1.9), `${collider}: its corner is there`);
		assert.equal(struck(down(11.2, 0)), null, `${collider}: 2 m across x`);
		assert.equal(struck(down(10, 2.2)), null, `${collider}: 4 m along z`);
	}
});

test('a parented dynamic body lands and turns as if it had no parent', LIMIT, async () => {
	const root = new THREE.Group();
	root.position.set(5, 1, 0);
	root.rotation.y = 0.7;
	root.scale.setScalar(0.5);
	const crate = new THREE.Mesh(new THREE.BoxGeometry(2, 2, 2), new THREE.MeshBasicMaterial());
	crate.position.set(4, 6, 0);
	crate.rotation.set(0.4, 0.2, 0);
	root.add(crate);
	const game = await play([GROUND, { id: 'Crate', node: 'Crate', components: { body: { type: 'dynamic' } } }], { installs, nodes: new Map([['Root', root], ['Crate', crate]]) });
	game.step(600);
	const at = crate.getWorldPosition(new THREE.Vector3());
	assertClose(at.y, 0.5, 0.01, 'a 1 m cube in the world, at rest');
	const up = new THREE.Vector3(0, 1, 0).transformDirection(crate.matrixWorld.clone().invert());
	assert.ok(Math.max(Math.abs(up.x), Math.abs(up.y), Math.abs(up.z)) > 0.999, 'it lies flat on a face');
	assertClose(crate.scale.x, 1, 1e-9, 'its scale is untouched');
});

test('mass is what was asked for, or density times volume', LIMIT, async () => {
	const game = await play([
		CRATE([0, 5, 0], { density: 200 }),
		{ id: 'Heavy', primitive: { shape: 'box', size: [1, 2, 1] }, transform: { position: [5, 5, 0] }, components: { body: { type: 'dynamic', mass: 40 } } },
		{ id: 'Ball', primitive: { shape: 'sphere', radius: 0.5 }, transform: { position: [9, 5, 0], scale: 2 }, components: { body: { type: 'dynamic', density: 100 } } },
	], { installs });
	assertClose(game.find('Crate').body.mass(), 200, 0.1, 'density');
	assertClose(game.find('Heavy').body.mass(), 40, 0.01, 'mass');
	assertClose(game.find('Ball').body.mass(), (100 * 4 * Math.PI) / 3, 0.5, 'a scaled ball');
	game.physics.applyImpulse(game.find('Heavy'), [80, 0, 0]);
	assertClose(game.physics.velocityOf(game.find('Heavy')).x, 2, 1e-4, 'impulse over mass');
});

test('raycast: distance, normal, entity, exclude and sensors, before the first step', LIMIT, async () => {
	const game = await play([
		GROUND,
		{ id: 'Roof', primitive: { shape: 'box', size: [4, 1, 4] }, transform: { position: [0, 5, 0] }, components: { body: {} } },
		{ id: 'Zone', transform: { position: [0, 8, 0] }, components: { body: { sensor: true, collider: 'box', size: [2, 2, 2] } } },
	], { installs });
	const { physics } = game;
	const hit = physics.raycast([0, 20, 0], [0, -3, 0], 100);
	assert.equal(hit.entity.id, 'Roof');
	assertClose(hit.distance, 14.5, 1e-4, 'distance, whatever the direction\'s length');
	assert.deepEqual(hit.normal.toArray().map(Math.round), [0, 1, 0]);
	assertClose(hit.point.y, 5.5, 1e-4, 'point');
	const under = physics.raycast(new THREE.Vector3(0, 20, 0), { x: 0, y: -1, z: 0 }, 100, { exclude: game.find('Roof') });
	assert.equal(under.entity.id, 'Ground');
	assertClose(under.distance, 20, 1e-4, 'the ground is at the plane');
	assert.equal(physics.raycast([0, 20, 0], [0, -1, 0], 100, { sensors: true }).entity.id, 'Zone');
	assert.equal(struck(physics.raycast([0, 20, 0], [0, -1, 0], 10)), null);
	assert.equal(struck(physics.raycast([0, 20, 0], [0, 0, 0], 10)), null);
});

test('teleport puts it there, still; moving the object by hand works too', LIMIT, async () => {
	const game = await play([GROUND, CRATE([0, 40, 0])], { installs });
	const crate = game.find('Crate');
	game.step(60);
	assert.ok(game.physics.velocityOf(crate).y < -4.5);
	game.physics.teleport(crate, [7, 0.5, -3], [0, Math.SQRT1_2, 0, Math.SQRT1_2]);
	assert.deepEqual(crate.position.toArray(), [7, 0.5, -3]);
	assert.equal(game.physics.velocityOf(crate).length(), 0);
	assertClose(game.physics.raycast([7, 5, -3], [0, -1, 0], 10).distance, 4, 1e-3, 'rays see it at once');
	game.step(120);
	assertClose(crate.position.x, 7, 0.01, 'stayed');
	assertClose(crate.quaternion.y, Math.SQRT1_2, 0.01, 'turned');
	crate.position.x = -20;
	game.step(1);
	assertClose(crate.body.translation().x, -20, 1e-3, 'the body went with the object');
	assert.throws(() => game.physics.teleport(crate, [1, NaN, 0]), /three numbers/);
});

test('an inactive entity stops simulating and carries on when it is back', LIMIT, async () => {
	const game = await play([GROUND, CRATE([0, 50, 0]), { ...CRATE([4, 50, 0]), id: 'Asleep', active: false }], { installs });
	const crate = game.find('Crate');
	assert.equal(struck(game.physics.raycast([4, 60, 0], [0, -1, 0], 20)), null, 'nor one that was never on');
	assert.equal(struck(game.physics.raycast([0, 60, 0], [0, -1, 0], 20)), 'Crate');
	crate.setActive(false);
	assert.equal(struck(game.physics.raycast([0, 60, 0], [0, -1, 0], 20)), null, 'rays pass through it at once');
	game.step(120);
	assert.equal(crate.position.y, 50);
	assert.equal(game.find('Asleep').position.y, 50);
	assert.equal(struck(game.physics.raycast([0, 60, 0], [0, -1, 0], 20)), null, 'and later');
	crate.setActive(true);
	assert.equal(struck(game.physics.raycast([0, 60, 0], [0, -1, 0], 20)), 'Crate', 'back at once');
	game.find('Asleep').setActive(true);
	game.step(60);
	assertClose(crate.position.y, 50 - 0.5 * 9.81 * 0.25, 0.05, 'fell for half a second');
	assertClose(game.find('Asleep').position.y, 50 - 0.5 * 9.81 * 0.25, 0.05, 'so did the one that began inactive');
});

test('drawn poses run between steps and never leak into the simulation', LIMIT, async () => {
	const game = await play([CRATE([0, 100, 0], { gravity_scale: 0 })], { installs });
	const crate = game.find('Crate');
	game.physics.setVelocity(crate, [12, 0, 0]); // 0.1 m a step
	const seen = [];
	for (let i = 0; i < 30; i++) {
		game.frame(1 / 200);
		seen.push(crate.position.x);
	}
	// After the first step each 5 ms frame draws 0.06 m further on, one step behind the truth.
	for (let i = 3; i < seen.length; i++) assertClose(seen[i] - seen[i - 1], 0.06, 0.002, `frame ${i}`);
	const steps = game.time.steps;
	assert.ok(crate.position.x < steps * 0.1 - 1e-4, 'it is drawn between two steps');
	game.step(1);
	assertClose(crate.position.x, (steps + 1) * 0.1, 1e-3, 'a step leaves the true pose on the object');
});

test('a kinematic body follows its object, moved in a fixed update or a frame, and carries what rests on it', LIMIT, async () => {
	class Slide extends Component {
		static type = 'slide_test';
		fixedUpdate(dt) {
			if (this.props.in === 'step') this.entity.position.x += dt;
		}
		update(dt) {
			if (this.props.in === 'frame') this.entity.position.x += dt;
		}
	}
	for (const when of ['step', 'frame']) for (const type of ['kinematic', 'static']) {
		const game = await play([
			{ id: 'Lift', primitive: { shape: 'box', size: [4, 1, 4] }, transform: { position: [0, 0.5, 0] }, components: { body: { type }, slide_test: { in: when } } },
			CRATE([0, 1.5, 0]),
		], { installs: [...installs, (registry) => registry.registerComponent(Slide)] });
		for (let i = 0; i < 288; i++) game.frame(1 / 144); // Two seconds on a 144 Hz screen
		const lift = game.find('Lift');
		assertClose(lift.position.x, 2, 0.02, `${type} moved in a ${when}: the lift`);
		assertClose(lift.body.translation().x, 2, 0.03, `${type} moved in a ${when}: its body`);
		// Moved once a frame, a platform goes in jerks as the steps see it, and what rests on it slips a little.
		assertClose(game.find('Crate').position.x, 2, when === 'step' ? 0.1 : 0.45, `${type} moved in a ${when}: the crate on it`);
		assertClose(game.find('Crate').position.y, 1.5, 0.02, 'still on top');
	}
});

test('the default gravity, a set one, and what a playtest reads', LIMIT, async () => {
	const moon = await play([CRATE([0, 100, 0])], { installs, settings: { physics: { gravity: [0, -1.62, 0] } } });
	moon.step(120);
	assertClose(moon.find('Crate').position.y, 100 - 0.81, 0.02, 'a second on the moon');
	const snap = moon.snapshot();
	assert.deepEqual(snap.systems.physics.bodies, { static: 0, kinematic: 0, dynamic: 1 });
	assert.equal(snap.entities[0].components.body.type, 'dynamic');
	assertClose(snap.entities[0].components.body.velocity[1], -1.62, 0.02, 'velocity');
	const { physics } = moon;
	moon.dispose();
	assert.equal(physics.world, null);
});

test('quantised, interleaved and unindexed geometry all make the right ground', LIMIT, async () => {
	const flat = land(20, 4);
	const packed = new THREE.Mesh(new THREE.BufferGeometry(), flat.material);
	const source = flat.geometry.attributes.position;
	packed.geometry.setAttribute('position', new THREE.BufferAttribute(new Int16Array([...source.array].map((v) => Math.round((v / 10) * 32767))), 3, true));
	packed.geometry.setIndex(flat.geometry.index);
	packed.scale.setScalar(10);
	const interleaved = new THREE.Mesh(new THREE.BufferGeometry(), flat.material);
	const data = new Float32Array((source.count * 5));
	for (let i = 0; i < source.count; i++) data.set([source.getX(i), source.getY(i), source.getZ(i), 9, 9], i * 5);
	interleaved.geometry.setAttribute('position', new THREE.InterleavedBufferAttribute(new THREE.InterleavedBuffer(data, 5), 3, 0));
	interleaved.geometry.setIndex(flat.geometry.index);
	const loose = new THREE.Mesh(flat.geometry.toNonIndexed(), flat.material);
	for (const [name, node] of Object.entries({ packed, interleaved, loose })) {
		const game = await play([{ id: 'Ground', node: 'Land', components: { body: {} } }, CRATE([3, 2, 3])], { installs, nodes: new Map([['Land', node]]) });
		game.step(240);
		assertClose(game.find('Crate').position.y, 0.5, 0.01, name);
		assert.equal(game.physics.raycast([9.9, 5, 9.9], [0, -1, 0], 10).entity.id, 'Ground');
		assert.equal(struck(game.physics.raycast([10.2, 5, 0], [0, -1, 0], 10)), null);
	}
});

test('surfaces, warnings and bodies that make no sense', LIMIT, async () => {
	const flat = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.MeshBasicMaterial());
	const game = await play([
		{ ...GROUND, components: { body: { surface: 'gravel' } } },
		{ id: 'Card', node: 'Card', transform: {}, components: { body: { type: 'dynamic' } } },
		{ id: 'Bowl', primitive: { shape: 'cone' }, transform: { position: [5, 2, 0] }, components: { body: { type: 'dynamic', collider: 'mesh' } } },
	], { installs, nodes: new Map([['Card', flat]]) });
	const { physics } = game;
	const [handle] = physics.records.get(game.find('Ground')).handles;
	assert.equal(physics.surfaceOf(handle), 'gravel');
	assert.equal(physics.surfaceOf(12345), 'tarmac');
	assert.equal(physics.entityOfCollider(handle).id, 'Ground');
	assert.ok(physics.entityOfCollider(12345) === null);
	assert.ok(game.find('Card').body.mass() > 0, 'a flat hull became a thin box');
	assert.match(physics.warnings[0], /Bowl.*hull/);
	game.step(60);
	assert.deepEqual(game.errors, []);
});

test('a rotation given as three angles is refused by name, not swallowed as NaN', LIMIT, async () => {
	const game = await play([GROUND, { id: 'Ramp', primitive: { shape: 'box', size: [4, 0.4, 4] }, transform: { position: [0, 1, 0], rotation: [-10, 0, 0] }, components: { body: {} } }], { installs: [install] });
	assert.equal(game.errors.length, 1);
	assert.match(JSON.stringify(game.errors[0]), /Ramp.*quaternion/);
	assert.equal(game.physics.records.has(game.find('Ramp')), false);
});
