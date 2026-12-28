// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Rapier's own test loses a capsule, a cylinder or a hull that is well inside a sensor, at some poses. Ours may not.

import assert from 'node:assert/strict';
import test from 'node:test';
import * as THREE from 'three/webgpu';

import { Component } from '../../src/core/component.js';
import { install } from '../../src/physics/index.js';
import { overlaps } from '../../src/physics/overlap.js';
import { LIMIT, play } from './helpers.mjs';

class Zone extends Component {
	static type = 'zone_test';
	init() {
		this.game.physics.ensureSensor(this.entity, this.props);
	}
}
const installs = [install, (registry) => registry.registerComponent(Zone)];
const VISITORS = {
	capsule: { primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, half: 0.9 },
	cylinder: { primitive: { shape: 'cylinder', radius: 0.35, height: 1 }, half: 0.5 },
	box: { primitive: { shape: 'box', size: [1.8, 1, 4.2] }, half: 0.5 },
	hull: { primitive: { shape: 'box', size: [1.8, 1, 4.2] }, half: 0.5, collider: 'hull' },
	ball: { primitive: { shape: 'sphere', radius: 0.35 }, half: 0.35 },
};

/** Still things `deep` metres into the tops of flat sensors, `aside` of their middles, far enough apart: the events they make. */
async function dip(visitor, shape, deep, steps = 40) {
	const { primitive, half, collider = 'auto' } = VISITORS[visitor];
	const entities = [];
	for (const [i, wide] of [1, 4, 10, 40].entries()) {
		for (const [j, high] of [0.2, 0.35, 0.5, 1].entries()) {
			for (const [k, aside] of [0, 1e-6, 1e-4, 0.013].entries()) {
				const at = [i * 100, j * 20, k * 100];
				const id = `${wide}x${high}+${aside}`;
				entities.push({ id: `Zone ${id}`, transform: { position: [at[0], at[1] - high / 2, at[2]] }, components: { zone_test: { shape, size: [wide, high, wide] } } });
				entities.push({ id, primitive, transform: { position: [at[0] + aside, at[1] + half - deep, at[2]] }, components: { body: { type: 'kinematic', collider } } });
			}
		}
	}
	const heard = new Map(entities.filter(({ primitive: seen }) => seen).map(({ id }) => [id, '']));
	const game = await play(entities, {
		installs,
		prepare: (made) => {
			made.on('trigger_enter', ({ entity, other }) => entity.id === `Zone ${other.id}` && heard.set(other.id, `${heard.get(other.id)}in `));
			made.on('trigger_exit', ({ entity, other }) => entity.id === `Zone ${other.id}` && heard.set(other.id, `${heard.get(other.id)}out `));
		},
	});
	game.step(steps);
	assert.deepEqual(game.errors, []);
	return { game, heard };
}

test('whatever stands still in a sensor went in once and has not left, and what stands just off it never went in', LIMIT, async () => {
	for (const shape of ['box', 'cylinder']) {
		for (const visitor of Object.keys(VISITORS)) {
			for (const deep of [0.003, 0.05, 0.12]) {
				const { heard } = await dip(visitor, shape, deep);
				assert.equal(heard.size, 64);
				assert.deepEqual([...heard].filter(([, events]) => events !== 'in '), [], `${visitor}, ${deep} m into a ${shape}`);
			}
			const { heard } = await dip(visitor, shape, -0.002, 4);
			assert.deepEqual([...heard].filter(([, events]) => events), [], `${visitor}, clear of a ${shape}`);
		}
	}
});

test('and it leaves once, when it is lifted out', LIMIT, async () => {
	const { game, heard } = await dip('capsule', 'box', 0.12);
	for (let i = 0; i < 30; i++) {
		for (const id of heard.keys()) game.find(id).position.y += 0.01;
		game.step(1);
	}
	assert.deepEqual([...heard].filter(([, events]) => events !== 'in out '), []);
});

test('a visitor trembling at the very edge of a sensor does not come and go', LIMIT, async () => {
	const { game, heard } = await dip('capsule', 'box', 0.0005);
	const homes = new Map([...heard.keys()].map((id) => [id, game.find(id).position.y]));
	for (let i = 0; i < 60; i++) {
		for (const [id, home] of homes) game.find(id).position.y = home + (i % 2 ? 0.001 : 0);
		game.step(1);
	}
	assert.deepEqual([...heard].filter(([, events]) => events !== 'in '), []);
});

test('the test itself agrees with the true distance between a capsule and a turned box', () => {
	let seed = 7;
	const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
	const span = (low, high) => low + (high - low) * random();
	const count = { touching: 0, apart: 0 };
	for (let i = 0; i < 4000; i++) {
		const size = [span(0.01, 5), span(0.01, 1), span(0.01, 5)];
		const half = span(0.05, 1);
		const radius = span(0.1, 0.5);
		const turned = i % 2 ? new THREE.Quaternion(span(-1, 1), span(-1, 1), span(-1, 1), span(-1, 1)).normalize() : new THREE.Quaternion();
		const at = i % 4 ? new THREE.Vector3(span(-5, 5), span(-2, 2), span(-5, 5)) : new THREE.Vector3(0, size[1] + half + radius - span(-0.1, 0.2), 0);
		// The distance to a box changes evenly along a line, down and then up: close in on the least of it.
		const back = turned.clone().invert();
		const distance = (t) => {
			const p = new THREE.Vector3(at.x, at.y + t, at.z).applyQuaternion(back).toArray();
			return Math.hypot(...p.map((value, axis) => Math.max(0, Math.abs(value) - size[axis])));
		};
		let low = -half;
		let high = half;
		for (let turn = 0; turn < 80; turn++) {
			const third = (high - low) / 3;
			if (distance(low + third) <= distance(high - third)) high -= third;
			else low += third;
		}
		const gap = Math.min(distance(low), distance(half), distance(-half)) - radius;
		if (Math.abs(gap) < 1e-7) continue;
		const own = { position: new THREE.Vector3(), quaternion: new THREE.Quaternion() };
		const box = { ...own, margin: 0, far: (d) => d.map((value, axis) => (value < 0 ? -size[axis] : size[axis])) };
		const capsule = { ...own, margin: radius, far: (d) => [0, d[1] < 0 ? -half : half, 0] };
		assert.equal(overlaps(box, { ...own, quaternion: turned }, capsule, { ...own, position: at }), gap < 0, `${i}: ${gap} m apart`);
		count[gap < 0 ? 'touching' : 'apart'] += 1;
	}
	assert.ok(count.touching > 500 && count.apart > 500, JSON.stringify(count));
});
