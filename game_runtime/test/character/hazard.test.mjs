// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';

import { install as installCharacter } from '../../src/character/index.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { GROUND, LIMIT, near, play } from '../physics/helpers.mjs';

const hero = (position) => ({ id: 'Hero', tags: ['player'], primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, transform: { position }, components: { character: {}, health: { max: 9 } } });

/** Stand there for 3.5 s: the lava's events, and what's left of nine lives. */
async function stand(entities) {
	const heard = [];
	const game = await play(entities, {
		installs: [installPhysics, installCharacter, installGameplay],
		prepare: (made) => {
			for (const name of ['trigger_enter', 'trigger_exit']) made.on(name, ({ entity, other }) => heard.push(`${name} ${entity.id} ${other.id}`));
		},
	});
	game.step(120 * 3.5);
	assert.deepEqual([game.errors, game.physics.warnings], [[], []]);
	return { heard, health: game.find('Hero').get('health').value, height: game.find('Hero').position.y };
}

// The sizes and depths where Rapier alone lost a character in the very middle: it was never in, or in and out all the time.
test('standing still in the very middle of flat lava is one entry, and a hit every second', LIMIT, async () => {
	for (const [wide, high, deep] of [[10, 1, 0.12], [10, 0.5, 0.07], [10, 0.2, 0.03], [10, 0.2, 0.04], [2, 0.2, 0.05], [40, 1, 0.1]]) {
		for (const aside of [0, 1e-6, 1e-4]) {
			const lava = { id: 'Lava', transform: { position: [0, deep - high / 2, 0] }, components: { body: { sensor: true, size: [wide, high, wide] }, hazard: {} } };
			const { heard, health } = await stand([GROUND, lava, hero([aside, 0.9, 0])]);
			assert.deepEqual([heard, health], [['trigger_enter Lava Hero'], 5], `${wide} x ${high} m, ${deep} m deep, ${aside} m aside`);
		}
	}
});

test('and so is standing on solid lava', LIMIT, async () => {
	for (const size of [[2, 1, 2], [10, 1, 10], [20, 1, 20]]) {
		const lava = { id: 'Lava', primitive: { shape: 'box', size }, transform: { position: [0, 4, 0] }, components: { hazard: {}, body: {} } };
		const { heard, health, height } = await stand([GROUND, lava, hero([0, 5.4, 0])]);
		assert.deepEqual([heard, health], [['trigger_enter Lava Hero'], 5], `${size}`);
		assert.ok(near(height, 5.4, 0.01), `standing on it, at ${height}`);
	}
});
