// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// What the guide topic `physics` says, checked on the engine.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

import { BODY_DEFAULTS } from '../../src/physics/body.js';
import { install } from '../../src/physics/index.js';
import { GROUND, LIMIT, near, play } from './helpers.mjs';

const ENGINE = new URL('../../src/index.js', import.meta.url).href;
const guide = await readFile(new URL('../../../src/scripts/mixar/modules/game_engine/core/guide/physics.md', import.meta.url), 'utf8');
const box = (id, size, position, body = {}, more = {}) => ({ id, primitive: { shape: 'box', size }, transform: { position }, components: { body }, ...more });

test('the props table is the component\'s defaults', () => {
	const table = guide.slice(guide.indexOf('## Props and defaults'), guide.indexOf('## Which `collider`'));
	const shown = {};
	for (const [, names, values] of table.matchAll(/^\| (`\w+`(?:, `\w+`)*) \| (`[^|]+`) \|/gm)) {
		const defaults = values.split(', ').map((value) => JSON.parse(value.slice(1, -1)));
		names.split(', ').forEach((name, i) => (shown[name.slice(1, -1)] = defaults[i] ?? defaults[0]));
	}
	assert.deepEqual(shown, BODY_DEFAULTS);
});

test('every body it shows is one the engine takes', LIMIT, async () => {
	const lines = [...guide.matchAll(/```json\n([\s\S]*?)```/g)].flatMap(([, block]) => block.trim().split('\n')).map((line) => JSON.parse(line));
	assert.ok(lines.length >= 4);
	for (const { object, components } of lines) {
		const game = await play([GROUND, box(object, [1, 1, 1], [0, 2, 0], components.body)], { installs: [install] });
		game.step(120);
		assert.deepEqual([game.errors, game.physics.warnings], [[], []]);
		for (const key of Object.keys(components.body)) assert.ok(key in BODY_DEFAULTS, key);
	}
});

test('the weights and speeds it gives: 500 kg for a 1 m crate, and what gets through a wall', LIMIT, async () => {
	const game = await play([GROUND, box('Crate', [1, 1, 1], [0, 0.5, 0], { type: 'dynamic' })], { installs: [install] });
	assert.ok(near(game.find('Crate').body.mass(), 500, 0.01));
	const through = async (speed, body, ccd) => {
		let count = 0;
		for (let i = 0; i < 20; i++) {
			const range = await play([
				box('Wall', [4, 4, 0.2], [0, 2, 10], body),
				{ id: 'Ball', primitive: { shape: 'sphere', radius: 0.1 }, transform: { position: [0, 2, i * 0.053] }, components: { body: { type: 'dynamic', gravity_scale: 0, ccd } } },
			], { installs: [install] });
			range.physics.setVelocity(range.find('Ball'), [0, 0, speed]);
			range.step(Math.ceil((120 * 14) / speed));
			if (range.find('Ball').position.z > 10) count += 1;
			range.dispose();
		}
		return count;
	};
	assert.equal(await through(10, { collider: 'mesh' }, false), 0);
	assert.ok(await through(15, { collider: 'mesh' }, false) > 0);
	assert.equal(await through(20, { collider: 'box' }, false), 0);
	assert.ok(await through(30, { collider: 'box' }, false) > 0);
	for (const collider of ['mesh', 'box']) assert.equal(await through(120, { collider }, true), 0, `${collider} with ccd`);
});

test('its script runs: the bomb throws what is loose and near, and not what is behind a wall', LIMIT, async () => {
	const [, code] = guide.match(/```js\n([\s\S]*?)```/);
	const { default: Bomb } = await import(`data:text/javascript,${encodeURIComponent(code.replace("from 'mixar'", `from '${ENGINE}'`))}`);
	const loose = (id, x, z) => box(id, [0.5, 0.5, 0.5], [x, 0.25, z], { type: 'dynamic', mass: 30 }, { tags: ['loose'] });
	const bomb = box('Bomb', [1, 1, 1], [0, 0.5, 0], { sensor: true });
	bomb.components.script = { files: [{ src: 'bomb.js' }] };
	const game = await play([
		GROUND, bomb, loose('Near', 3, 0), loose('Hidden', -4, 0), loose('Far', 0, 12), box('Wall', [0.3, 3, 3], [-2, 1.5, 0]),
		box('Hero', [0.5, 0.5, 0.5], [0, 3, 0], { type: 'dynamic' }, { tags: ['player'] }),
	], { installs: [install], scripts: { 'bomb.js': Bomb } });
	game.step(240);
	assert.deepEqual(game.errors, []);
	assert.ok(game.find('Bomb') === null, 'it went off');
	assert.ok(game.find('Near').position.x > 5, `${game.find('Near').position.x}`);
	assert.ok(near(game.find('Hidden').position.x, -4, 0.01) && near(game.find('Far').position.z, 12, 0.01));
});
