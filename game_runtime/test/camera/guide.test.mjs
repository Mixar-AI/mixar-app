// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The numbers the guide topic `camera` gives, measured on the engine's camera.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { MODES, cycleOf, defaultMode } from '../../src/camera/camera.js';
import { chaseFeel, chaseFrame } from '../../src/camera/math.js';
import { install as installCamera } from '../../src/camera/index.js';
import { install as installInput } from '../../src/input/index.js';
import { Component } from '../../src/core/component.js';
import { Game } from '../../src/core/game.js';
import { normalizeManifest } from '../../src/core/manifest.js';
import { Registry } from '../../src/core/registry.js';

const guide = await readFile(new URL('../../../src/scripts/mixar/modules/game_engine/core/guide/camera.md', import.meta.url), 'utf8');
const flat = guide.replace(/\s+/g, ' ');
const patches = [...guide.matchAll(/```json\n([\s\S]*?)```/g)].map((match) => JSON.parse(match[1]));
const row = (start) => guide.split('\n').find((line) => line.startsWith(`| ${start} |`));
const names = (text) => [...text.matchAll(/`(\w+)`/g)].map(([, name]) => name);

class Car extends Component {
	static type = 'vehicle';
	static defaults = { forward: '+z' };
}
const MAN = { id: 'Man', tags: ['player'], primitive: { shape: 'box', size: [0.6, 1.8, 0.6] }, transform: { position: [0, 0.9, 0] } };

async function make(camera, entities = [MAN]) {
	const registry = new Registry();
	installInput(registry);
	installCamera(registry);
	registry.registerComponent(Car);
	const eye = new THREE.PerspectiveCamera(40);
	const { manifest, warnings } = normalizeManifest({ format: 'mixar.game/1', screens: { title: false }, entities, camera });
	assert.deepEqual(warnings, []);
	const game = new Game(manifest, { registry, scene: new THREE.Scene(), platform: { nodes: new Map([['Camera', eye]]), cameras: [eye] } });
	await game.init();
	game.start();
	game.frame(1 / 60);
	return game;
}

test('the automatic modes and what C goes through', () => {
	const player = (type) => ({ has: (name) => name === type });
	assert.deepEqual(names(row('a `vehicle`')).slice(1), [defaultMode(player('vehicle')), ...cycleOf('chase', player('vehicle'))]);
	assert.deepEqual(names(row('anything else')), [defaultMode(player('')), ...cycleOf('third_person', player(''))]);
	assert.deepEqual(names(row('no player at all')), [defaultMode(null)]);
	for (const mode of MODES) assert.ok(guide.includes(`\n## ${mode}\n`) && row(`\`${mode}\``), mode);
});

test('every patch is a camera the engine takes, in the mode it names', async () => {
	for (const { camera, rules } of patches) {
		if (rules) continue;
		const game = await make(camera);
		assert.deepEqual(game.errors, []);
		assert.equal(game.camera.mode, camera.mode || 'third_person');
		if (camera.fov) assert.equal(game.camera._rig.view.fov, camera.fov);
	}
});

test('an empty list locks the view, and a script can follow something else', async () => {
	const boss = { id: 'Boss', primitive: { shape: 'box', size: [1, 1, 1] }, transform: { position: [30, 1, 0] } };
	const run = (game, frames) => {
		for (let i = 0; i < frames; i++) game.frame(1 / 60);
	};
	for (const [camera, after] of [[{ modes: [] }, 'third_person'], [{}, 'first_person']]) {
		const game = await make(camera);
		game.input.setVirtual('camera', 1);
		run(game, 3);
		assert.equal(game.camera.mode, after);
	}
	const game = await make({}, [MAN, boss]);
	game.camera.target = 'Boss';
	run(game, 120);
	assert.ok(Math.abs(game.camera.active.position.x - 30) < 1);
	game.camera.target = null;
	run(game, 120);
	assert.ok(Math.abs(game.camera.active.position.x) < 1);
	const still = await make({ mode: 'fixed', node: 'Boss' }, [MAN, boss]);
	assert.deepEqual([still.camera.mode, still.errors], ['fixed', []]);
	assert.equal(still.camera.active.position.x, 30);
});

test('the automatic sizes', async () => {
	const { distance, height } = chaseFrame({ length: 4.4, height: 1.4 });
	assert.ok(flat.includes(`${distance.toFixed(1)} behind, ${height.toFixed(1)} above`));
	assert.equal(chaseFeel(100, 55).fov - 55, 14);
	const third = await make({});
	const { view } = third.camera._rig;
	assert.ok(flat.includes(`gets ${view.position.distanceTo(view.target).toFixed(1)} and ${view.target.y.toFixed(2)}.`), `${view.position.distanceTo(view.target)} ${view.target.y}`);
	const down = -Math.asin(view.target.clone().sub(view.position).normalize().y);
	assert.ok(flat.includes(`\`pitch\` ${THREE.MathUtils.radToDeg(down).toFixed(2)} is`), String(down));
	const eyes = await make({ mode: 'first_person' });
	assert.ok(Math.abs(eyes.camera._rig.view.position.y - 1.8 * 0.92) < 1e-6 && flat.includes('92% of the character'));
	const above = await make({ mode: 'top_down' });
	assert.ok(Math.abs(above.camera._rig.view.position.distanceTo(above.camera._rig.view.target) - 12) < 0.2, 'never nearer than 12');
	assert.deepEqual([third.camera.active.near, third.camera.active.far], [0.1, 4000]);
});
