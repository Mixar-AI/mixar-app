// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The guide topic `input` against the bindings the engine really has.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

import { DEFAULT_BINDINGS, normaliseBindings } from '../../src/input/bindings.js';
import { touchLayout } from '../../src/input/touch.js';
import { controlsOf } from '../../src/ui/format.js';
import { PLAYER, makeGame } from '../gameplay/fixtures.mjs';

const guide = await readFile(new URL('../../../src/scripts/mixar/modules/game_engine/core/guide/input.md', import.meta.url), 'utf8');
const patches = [...guide.matchAll(/```json\n([\s\S]*?)```/g)].map((match) => JSON.parse(match[1]));
const rows = [...guide.split('## The standard actions')[1].split('\n## ')[0].matchAll(/^\| (`.*?) \| (.*?) \| (.*?) \| (.*?) \|$/gm)];

const KEYS = { KeyW: 'W', KeyA: 'A', KeyS: 'S', KeyD: 'D', ArrowUp: 'Up', ArrowDown: 'Down', ArrowLeft: 'Left', ArrowRight: 'Right', ShiftLeft: 'Shift', ShiftRight: 'Shift', KeyE: 'E', KeyJ: 'J', Mouse0: 'left mouse button', KeyR: 'R', KeyC: 'C', Escape: 'Escape', KeyP: 'P', Space: 'Space' };
const BUTTONS = { 0: 'A', 2: 'X', 3: 'Y', 4: 'LB', 5: 'RB', 6: 'left trigger', 7: 'right trigger', 8: 'Back', 9: 'Start', 10: 'left stick pressed' };
const AXES = ['left stick', 'left stick', 'right stick', 'right stick'];

test('the table has every action with its real keys and buttons', () => {
	const told = new Map(rows.flatMap(([, names, , keys, pad]) => [...names.matchAll(/`(\w+)`/g)].map(([, name]) => [name, { keys, pad }])));
	const actions = Object.keys(DEFAULT_BINDINGS).filter((name) => !name.startsWith('menu_'));
	assert.deepEqual([...told.keys()].sort(), actions.sort());
	for (const name of actions) {
		const bindings = normaliseBindings(DEFAULT_BINDINGS[name]);
		const { keys, pad } = told.get(name);
		const real = new Set(bindings.flatMap((binding) => binding.keys.map((code) => KEYS[code])));
		assert.deepEqual(new Set(keys === 'mouse' ? [] : keys.split(/[,;] /)), real, `${name}: ${keys}`);
		const parts = new Set(bindings.flatMap(({ buttons, axes }) => [...buttons.map((n) => BUTTONS[n]), ...axes.map((n) => AXES[n])]));
		assert.deepEqual(new Set(pad.split(', ')), parts, `${name}: ${pad}`);
	}
});

test('the examples do what the text says', async () => {
	const [own, jump, controls, touch, aim] = patches;
	const custom = await makeGame({ entities: [PLAYER], ...own });
	for (const [code, name, value] of [['KeyH', 'horn', 1], ['KeyB', 'boost', 1], ['KeyQ', 'lean', -1]]) {
		custom.input.press(code);
		custom.step(1);
		assert.equal(custom.input.axis(name), value, name);
	}
	const replaced = await makeGame({ entities: [PLAYER], ...jump });
	assert.deepEqual(replaced.input.keysOf('jump'), [{ keys: ['Space', 'KeyK'], scale: 1 }]);
	const listed = await makeGame({ entities: [PLAYER], ...controls });
	assert.deepEqual(controlsOf(listed), controls.hud.controls);
	assert.deepEqual(touchLayout(await makeGame({ entities: [PLAYER], ...touch })), { layout: 'stick', buttons: ['jump', 'interact'] });
	assert.deepEqual(touchLayout(await makeGame({ entities: [PLAYER], input: { touch: false } })), { layout: 'none', buttons: [] });
	const aiming = await makeGame({ entities: [], player: null, ...aim });
	assert.equal(aiming.input.pointerMode, 'aim');
	assert.deepEqual(touchLayout(aiming), { layout: 'none', buttons: [] });
	for (const { keys, does } of controlsOf(aiming)) assert.ok(guide.includes(`\`${keys[0]}\` ${does}`), `${keys} ${does}`);
});
