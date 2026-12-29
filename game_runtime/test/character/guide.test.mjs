// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// What the guide topic `character` says, checked on the engine.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

import { STATES } from '../../src/character/animator.js';
import { Character } from '../../src/character/component.js';
import { LIMIT, near } from '../physics/helpers.mjs';
import { BOX, run, walk } from './helpers.mjs';

const ENGINE = new URL('../../src/index.js', import.meta.url).href;
const guide = await readFile(new URL('../../../src/scripts/mixar/modules/game_engine/core/guide/character.md', import.meta.url), 'utf8');

test('the props table is the component\'s defaults, and the states are the animator\'s', () => {
	const table = guide.slice(guide.indexOf('## Props and defaults'), guide.indexOf('## How it moves'));
	const shown = {};
	for (const [, names, values] of table.matchAll(/^\| (`\w+`(?:, `\w+`)*) \| (`[^|]+`) \|/gm)) {
		const defaults = values.split(', ').map((value) => JSON.parse(value.slice(1, -1)));
		names.split(', ').forEach((name, i) => (shown[name.slice(1, -1)] = defaults[i]));
	}
	assert.deepEqual(shown, Character.defaults);
	assert.deepEqual([...guide.match(/^States: (.*?)\./m)[1].matchAll(/`(\w+)`/g)].map(([, name]) => name), STATES);
});

test('the distances it gives: a running jump, a thrown walker, pushed crates', LIMIT, async () => {
	const { game, entity, character } = await walk();
	run(game, 1, { move_y: 1, run: 1 });
	const from = entity.position.z;
	let left = false;
	run(game, 2, { move_y: 1, run: 1, jump: 1 }, () => {
		left ||= !character.grounded;
		return !(left && character.grounded);
	});
	assert.ok(near(entity.position.z - from, 6.9, 0.1), `${entity.position.z - from} m`);
	const thrown = await walk();
	thrown.game.physics.setVelocity(thrown.entity, [0, 8, 0]);
	let top = 0;
	run(thrown.game, 1, {}, () => (top = Math.max(top, thrown.entity.position.y - 0.9)) >= 0);
	assert.ok(near(top, 3.3, 0.06), `${top} m`);
	for (const [mass, metres] of [[20, 3], [200, 1.7], [1000, 0.5]]) {
		const push = await walk({}, { more: [BOX('Crate', [1, 1, 1], [0, 0.5, 2], { components: { body: { type: 'dynamic', mass } } })] });
		run(push.game, 3, { move_y: 1 });
		assert.ok(near(push.game.find('Crate').position.z - 2, metres, 0.25), `${mass} kg: ${push.game.find('Crate').position.z - 2} m`);
	}
});

test('its script runs: the follower comes up to the player and stops', LIMIT, async () => {
	const [, code] = guide.match(/```js\n([\s\S]*?)```/);
	const { default: Follower } = await import(`data:text/javascript,${encodeURIComponent(code.replace("from 'mixar'", `from '${ENGINE}'`))}`);
	const dog = { id: 'Dog', primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, transform: { position: [5, 0.9, -9] }, components: { character: { controls: 'none' }, script: { files: [{ src: 'follower.js' }] } } };
	const { game, entity } = await walk({}, { more: [dog], scripts: { 'follower.js': Follower } });
	run(game, 5);
	assert.deepEqual(game.errors, []);
	const away = game.find('Dog').position.distanceTo(entity.position);
	assert.ok(away > 1.5 && away < 2.05, `${away} m`);
	assert.ok(game.find('Dog').get('character').speed < 0.05);
});
