// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Game, normalizeManifest } from '../../src/index.js';

test('samples/drive: down the road at half throttle, over the ramp, onto a coin and through the gate', async () => {
	const raw = JSON.parse(await readFile(new URL('../../samples/drive/game.json', import.meta.url), 'utf8'));
	const { manifest, errors, warnings } = normalizeManifest(raw);
	assert.deepEqual([errors, warnings], [[], []]);
	const game = new Game(manifest, { headless: true, scene: new THREE.Scene() });
	await game.init();
	game.start();
	game.input.setVirtual('throttle', 0.55);
	const up = new THREE.Vector3();
	let highest = 0;
	for (let i = 0; i < 30 && game.state === 'playing'; i++) {
		game.step(60);
		highest = Math.max(highest, game.player.position.y);
		assert.ok(up.set(0, 1, 0).applyQuaternion(game.player.quaternion).y > 0.5, 'the car stays on its wheels');
	}
	assert.equal(game.state, 'won');
	assert.ok(highest > 1.5, 'it went over the ramp');
	assert.ok(game.vars.get('score') > 0, 'it took the coin on the way');
	assert.deepEqual(game.errors, []);
	game.dispose();
});
