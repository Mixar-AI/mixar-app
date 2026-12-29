// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Trigger pads as people make them: flat on the floor, or with their tops level with it. Whatever crosses one sets it off.

import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three/webgpu';

import { install as installCharacter } from '../../src/character/index.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { install as installVehicle } from '../../src/vehicle/index.js';
import { model } from '../vehicle/helpers.mjs';
import { GROUND, LIMIT, near, play } from './helpers.mjs';

const AT = 8; // m ahead
const zone = (y, components, more = {}) => ({ id: 'Pad', transform: { position: [0, y, AT] }, components, ...more });
const flat = () => {
	const mesh = new THREE.Mesh(new THREE.PlaneGeometry(3, 3).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial());
	mesh.name = 'Pad';
	mesh.position.set(0, 0, AT);
	return new Map([['Pad', mesh]]);
};
const PADS = {
	'no height at all': [zone(0, { body: { sensor: true, size: [3, 0, 3] }, trigger: {} })],
	'1 cm, its top on the floor': [zone(-0.005, { body: { sensor: true, size: [3, 0.01, 3] }, trigger: {} })],
	'0.3 m, its top on the floor': [zone(-0.15, { body: { sensor: true, size: [3, 0.3, 3] }, trigger: {} })],
	'1 m, its top on the floor': [zone(-0.5, { body: { sensor: true, size: [3, 1, 3] }, trigger: {} })],
	'flat, and 7 cm under the floor': [zone(-0.07, { body: { sensor: true, size: [3, 0, 3] }, trigger: {} })],
	'flat, and 7 cm over it': [zone(0.07, { body: { sensor: true, size: [3, 0, 3] }, trigger: {} })],
	'a flat cylinder': [zone(0, { body: { sensor: true, collider: 'cylinder', radius: 1.5, height: 0.001 }, trigger: {} })],
	'a plane': [zone(0, { trigger: {} }, { primitive: { shape: 'plane', size: [3, 3] } })],
	'a plane with a sensor body': [zone(0, { body: { sensor: true }, trigger: {} }, { primitive: { shape: 'plane', size: [3, 3] } })],
	'a thin box': [zone(0, { trigger: {} }, { primitive: { shape: 'box', size: [3, 0.01, 3] } })],
	'a flat mesh': [{ id: 'Pad', node: 'Pad', components: { trigger: {} } }, flat],
	'the hull of a flat mesh': [{ id: 'Pad', node: 'Pad', components: { body: { sensor: true, collider: 'hull' }, trigger: {} } }, flat],
};
const MOVERS = {
	walker: { entity: { id: 'Me', primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, transform: { position: [0, 0.9, 0] }, components: { character: {} } }, controls: { move_y: 1 }, seconds: 5 },
	car: { entity: { id: 'Me', node: 'Me', components: { vehicle: {} } }, controls: { throttle: 0.4 }, seconds: 5, nodes: () => [['Me', model()]] },
};

for (const [kind, { entity, controls, seconds, nodes = () => [] }] of Object.entries(MOVERS)) {
	test(`a ${kind} sets off a pad on the floor, once, however thin it is or deep it goes`, LIMIT, async () => {
		const missed = [];
		for (const [name, [pad, more = () => []]] of Object.entries(PADS)) {
			const heard = [];
			const game = await play([GROUND, pad, { ...entity, tags: ['player'] }], {
				installs: [installPhysics, installCharacter, installVehicle, installGameplay],
				nodes: new Map([...nodes(), ...more()]),
				prepare: (made) => {
					for (const event of ['trigger_enter', 'trigger_exit']) made.on(event, () => heard.push(event));
				},
			});
			for (const [control, value] of Object.entries(controls)) game.input.setVirtual(control, value);
			game.step(120 * seconds);
			assert.deepEqual([game.errors, game.physics.warnings], [[], []], name);
			assert.ok(game.find('Me').position.z > AT + 4, `${name}: it got to ${game.find('Me').position.z}`);
			if (heard.join() !== 'trigger_enter,trigger_exit') missed.push(`${name}: ${heard.join() || 'nothing'}`);
		}
		assert.deepEqual(missed, []);
	});
}

test('a stone 12 cm over flat lava is in its reach, and one 13 cm over it is not', LIMIT, async () => {
	for (const [up, hurt] of [[0.12, 1], [0.13, 0]]) {
		let hits = 0;
		const game = await play([
			{ id: 'Lava', primitive: { shape: 'plane', size: [30, 30] }, components: { hazard: {} } },
			{ id: 'Stone', primitive: { shape: 'box', size: [4, 1, 4] }, transform: { position: [0, up - 0.5, 0] }, components: { body: {} } },
			{ ...MOVERS.walker.entity, transform: { position: [0, 0.9 + up, 0] }, tags: ['player'] },
		], { installs: [installPhysics, installCharacter, installGameplay], prepare: (made) => made.on('trigger_enter', () => (hits += 1)) });
		game.step(120);
		assert.deepEqual([game.errors, hits], [[], hurt], `${up} m`);
	}
});

const SMALL = {
	'a box': [{ size: [3, 0, 0.02] }, [3, 0.2, 0.2]],
	'a cylinder': [{ collider: 'cylinder', radius: 1.5, height: 0.01 }, [3, 0.2, 3]],
	'a rod': [{ collider: 'cylinder', radius: 0.01, height: 2 }, [0.2, 2, 0.2]],
	'a capsule': [{ collider: 'capsule', radius: 0.02, height: 1 }, [0.2, 1.16, 0.2]],
	'a ball': [{ collider: 'sphere', radius: 0.03 }, [0.2, 0.2, 0.2]],
	'a primitive box': [{}, [3, 0.2, 0.3], { shape: 'box', size: [3, 0.01, 0.3] }],
	'a primitive ball': [{}, [0.2, 0.2, 0.2], { shape: 'sphere', radius: 0.05 }],
	'a cone': [{}, [1, 0.2, 1], { shape: 'cone', radius: 0.5, height: 0.05 }],
	'a plane': [{}, [40, 0.2, 40], { shape: 'plane', size: [40, 40] }],
	'a hull': [{ collider: 'hull' }, [3, 0.2, 0.3], { shape: 'box', size: [3, 0.01, 0.3] }],
	'a flat hull': [{ collider: 'hull' }, [3, 0.2, 3], { shape: 'plane', size: [3, 3] }],
	'a box with some size to it': [{ size: [0.2, 0.3, 4] }, [0.2, 0.3, 4]],
	'a ball with some size to it': [{ collider: 'sphere', radius: 0.4 }, [0.8, 0.8, 0.8]],
	'a hull with some size to it': [{ collider: 'hull' }, [1, 0.25, 2], { shape: 'box', size: [1, 0.25, 2] }],
};

/** What a body's one collider measures along its own axes, and where its middle is. */
function measured(game, id) {
	const { handles } = game.physics.records.get(game.find(id));
	assert.equal(handles.length, 1, id);
	const collider = game.physics.world.getCollider(handles[0]);
	const { shape } = collider;
	if (shape.vertices) {
		const box = new THREE.Box3().setFromArray(shape.vertices);
		return { size: box.getSize(new THREE.Vector3()).toArray(), middle: box.getCenter(new THREE.Vector3()).y };
	}
	const { radius, halfHeight = 0, halfExtents: half } = shape;
	const round = shape.type === game.physics.RAPIER.ShapeType.Capsule || !halfHeight ? radius : 0;
	return { size: half ? [half.x * 2, half.y * 2, half.z * 2] : [radius * 2, (halfHeight + round) * 2, radius * 2], middle: collider.translation().y };
}

test('a sensor is 20 cm thick at the least, about its own middle, and keeps its size when it is more', LIMIT, async () => {
	const entities = Object.entries(SMALL).map(([id, [body, , primitive]]) => ({ id, ...(primitive && { primitive }), components: { body: { sensor: true, ...body } } }));
	const game = await play(entities, { installs: [installPhysics] });
	for (const [id, [, wanted]] of Object.entries(SMALL)) {
		const { size, middle } = measured(game, id);
		assert.ok(size.every((length, axis) => near(length, wanted[axis], 1e-5)), `${id}: ${size}`);
		assert.ok(near(middle, 0, 1e-5), `${id}: its middle is at ${middle}`);
	}
});

test('a solid stays as thin as it is', LIMIT, async () => {
	const game = await play([
		{ id: 'Tile', components: { body: { size: [3, 0.02, 3] } } },
		{ id: 'Board', primitive: { shape: 'box', size: [3, 0.02, 1] }, components: { body: { type: 'dynamic', collider: 'hull' } } },
		{ id: 'Sheet', primitive: { shape: 'plane', size: [3, 3] }, components: { body: {} } },
	], { installs: [installPhysics] });
	for (const id of ['Tile', 'Board']) assert.ok(near(measured(game, id).size[1], 0.02, 1e-6), `${id}: ${measured(game, id).size}`);
	const sheet = measured(game, 'Sheet');
	assert.ok(near(sheet.middle + sheet.size[1] / 2, 0, 1e-6), `the top of a plane: ${sheet.middle} + ${sheet.size[1]} / 2`);
});
