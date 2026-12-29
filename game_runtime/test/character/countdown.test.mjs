// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';

import { install as installCharacter } from '../../src/character/index.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { install as installRules } from '../../src/rules/index.js';
import { GROUND, LIMIT, near, play } from '../physics/helpers.mjs';

test('nobody walks or jumps before "go", player or script, and then both go at once', LIMIT, async () => {
	const walker = (id, x, controls, tags) => ({ id, tags, primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, transform: { position: [x, 0.9, 0] }, components: { character: { controls } } });
	const gate = { id: 'Gate', transform: { position: [0, 1, 500] }, components: { checkpoint: { index: 0 } } };
	const game = await play([GROUND, gate, walker('Me', 0, 'player', ['player']), walker('Rival', 6, 'none', [])], {
		installs: [installPhysics, installCharacter, installGameplay, installRules],
		prepare: (made) => (made.manifest.rules = { mode: 'race', laps: 1, countdown: 3 }),
	});
	const [me, rival] = ['Me', 'Rival'].map((id) => game.find(id));
	rival.get('character').setInput({ move_y: 1, run: true, jump: true });
	for (const [name, value] of Object.entries({ move_y: 1, run: 1 })) game.input.setVirtual(name, value);
	let highest = 0;
	for (let i = 0; i < 120 * 2.95; i++) {
		game.step(1);
		highest = Math.max(highest, rival.position.y);
	}
	assert.ok(game.rules.countdown > 0);
	for (const one of [me, rival]) assert.ok(Math.abs(one.position.z) < 0.01, `${one.id} is at ${one.position.z} before "go"`);
	assert.ok(near(highest, 0.9, 0.02), `the rival got ${highest - 0.9} m off the ground`);
	rival.get('character').setInput({ jump: false });
	game.step(120 * 2.05);
	assert.equal(game.rules.countdown, null);
	assert.ok(rival.position.z > 10, `${rival.position.z}`);
	assert.ok(near(me.position.z, rival.position.z, 0.1), `me ${me.position.z}, the rival ${rival.position.z}`);
	assert.deepEqual(game.errors, []);
});
