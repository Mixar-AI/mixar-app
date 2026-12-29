// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { inkOn } from '../../src/ui/dom.js';
import { MenuModel, screenContent, screenFor, shouldPause } from '../../src/ui/flow.js';
import { controlsOf, formatDistance, formatGear, formatSpeed, formatTime, formatTimeLeft, formatValue, hudPlan, keyLabel, labelOf, resultsOf } from '../../src/ui/format.js';
import { UiSystem } from '../../src/ui/index.js';
import { markerAt } from '../../src/ui/waypoint.js';
import { PLAYER, makeGame, near, seconds } from '../gameplay/fixtures.mjs';

test('times: cut to the hundredth, never rounded up to a time not reached', () => {
	assert.equal(formatTime(83.456), '1:23.45');
	assert.equal(formatTime(59.999), '0:59.99');
	assert.equal(formatTime(0.29 + 0.01), '0:00.30');
	assert.equal(formatTime(3605.5, 1), '60:05.5');
	assert.equal(formatTime(-1), '0:00.00');
	assert.equal(formatTime(undefined, 0), '0:00');
});

test('a countdown reads zero only when it is over', () => {
	assert.equal(formatTimeLeft(90), '1:30');
	assert.equal(formatTimeLeft(89.2), '1:30');
	assert.equal(formatTimeLeft(9.91), '0:10.0');
	assert.equal(formatTimeLeft(0.01), '0:00.1');
	assert.equal(formatTimeLeft(0), '0:00');
});

test('speeds, gears, distances, numbers, names', () => {
	assert.deepEqual(formatSpeed(27.78), { value: '100', label: 'km/h' });
	assert.deepEqual(formatSpeed(-10, 'mph'), { value: '22', label: 'mph' });
	assert.deepEqual(formatSpeed(NaN, 'ms'), { value: '0', label: 'm/s' });
	assert.deepEqual([-1, 0, 3, undefined].map(formatGear), ['R', 'N', '3', '']);
	assert.deepEqual([12, 988, 1540].map(formatDistance), ['10 m', '990 m', '1.5 km']);
	assert.deepEqual([12345, 0.1 + 0.2, null, 'gold'].map(formatValue), ['12,345', '0.3', '', 'gold']);
	assert.equal(labelOf('coins_left'), 'Coins left');
	assert.deepEqual(['KeyW', 'ArrowUp', 'Space', 'Digit1', 'Mouse0', 'ShiftLeft'].map(keyLabel), ['W', 'Up', 'Space', '1', 'Click', 'Shift']);
});

const facts = { vehicle: false, health: false, mode: 'free', lives: 0, timeLimit: 0, target: 0, laps: 0 };

test('the HUD follows the game, and the manifest has the last word', () => {
	const free = hudPlan({}, facts);
	assert.deepEqual([free.speed, free.timer, free.lap, free.health, free.lives, free.waypoint], [null, null, false, false, false, false]);
	assert.equal(free.score.auto, true, 'a score shows itself once there is one');

	const race = hudPlan({}, { ...facts, vehicle: true, mode: 'race', laps: 3 });
	assert.deepEqual([race.speed, race.timer, race.lap, race.waypoint], ['kmh', 'up', true, true]);
	assert.equal(hudPlan({}, { ...facts, mode: 'race', laps: 1 }).lap, false, 'one lap needs no counter');
	assert.equal(hudPlan({}, { ...facts, mode: 'collect', timeLimit: 60 }).timer, 'down');
	assert.equal(hudPlan({}, { ...facts, mode: 'collect' }).left, true);

	const own = hudPlan({ speed: 'mph', timer: false, score: { label: 'Gold', var: 'gold', target: 5 }, vars: { keys: 'Keys', best_run: true } }, { ...facts, vehicle: true, mode: 'race' });
	assert.deepEqual([own.speed, own.timer], ['mph', null]);
	assert.deepEqual(own.score, { label: 'Gold', var: 'gold', target: 5, auto: false });
	assert.deepEqual(own.vars, [{ name: 'keys', label: 'Keys' }, { name: 'best_run', label: 'Best run' }]);
	assert.equal(hudPlan({ score: false }, facts).score, null);
	assert.equal(hudPlan({ score: 'Coins' }, facts).score.label, 'Coins');
	assert.equal(hudPlan({ speed: true }, facts).speed, 'kmh');
});

test('each state has its screen', () => {
	assert.equal(screenFor('ready', { title: true }), 'title');
	assert.equal(screenFor('ready', { title: false }), null);
	assert.equal(screenFor('playing', { title: true, pause: true }), null);
	assert.equal(screenFor('paused', { pause: true }), 'pause');
	assert.equal(screenFor('paused', { pause: false }), null, 'a script that pauses a game with no pause screen');
	assert.equal(screenFor('won', {}), 'win');
	assert.equal(screenFor('lost', {}), 'lose');
	assert.equal(screenFor('won', { win: false }), null);
});

test('what stops the game: the button always, a lost window only when it should', () => {
	const screens = { pause: true };
	assert.equal(shouldPause('button', { state: 'playing', screens, autoPause: false }), true);
	assert.equal(shouldPause('blur', { state: 'playing', screens }), true);
	assert.equal(shouldPause('blur', { state: 'playing', screens, autoPause: false }), false);
	assert.equal(shouldPause('pointer', { state: 'won', screens }), false);
	assert.equal(shouldPause('button', { state: 'playing', screens: { pause: false } }), false);
});

test('screens offer the right things, first the likely one', () => {
	const manifest = { title: 'Dune Run', description: 'Three laps.', screens: { win: { title: 'Finished' } } };
	const title = screenContent('title', { manifest });
	assert.deepEqual([title.heading, title.text, title.items[0].act, title.anywhere], ['Dune Run', 'Three laps.', 'start', 'start']);
	const pause = screenContent('pause', { manifest, volume: 0.8 });
	assert.deepEqual(pause.items.map((item) => item.act || item.slider), ['resume', 'restart', 'volume']);
	assert.equal(screenContent('pause', { manifest }).items.length, 2, 'no slider without sound');
	const win = screenContent('win', { manifest, info: { message: 'All coins found' }, results: [{ label: 'Time', value: '0:41.20' }] });
	assert.deepEqual([win.heading, win.text, win.rows.length, win.items[0].act], ['Finished', 'All coins found', 1, 'restart']);
	assert.equal(screenContent('lose', { manifest, info: { message: 'Out of time' } }).heading, 'Out of time');
	assert.equal(screenContent('lose', { manifest }).heading, 'Game over');
	const shop = screenContent('shop', { manifest, info: { title: 'Shop', buttons: [{ label: 'Buy', actions: [{ do: 'add_var', name: 'gold', by: -5 }] }, { label: 'Leave' }] } });
	assert.deepEqual(shop.items.map(({ label, act, actions }) => [label, act, actions.length]), [['Buy', 'close', 1], ['Leave', 'close', 0]]);
	assert.equal(screenContent('note', { manifest }).items[0].label, 'Continue');
});

test('a menu goes round, and only a slider answers left and right', () => {
	const menu = new MenuModel([{ label: 'Resume' }, { label: 'Restart' }, { label: 'Volume', slider: 'volume', value: 0.8 }]);
	assert.equal(menu.adjust(1), null);
	assert.equal(menu.move(-1), 2);
	assert.deepEqual([menu.adjust(1), menu.adjust(1), menu.adjust(1)], [0.9, 1, 1]);
	for (let i = 0; i < 12; i++) menu.adjust(-1);
	assert.equal(menu.item.value, 0);
	assert.equal(menu.move(1), 0);
	assert.equal(new MenuModel([]).item, null);
});

test('the marker sits on what it marks, and at the edge points the way to turn', () => {
	const at = (x, y, z) => markerAt(new THREE.Vector3(x, y, z), 60, 16 / 9);
	const ahead = at(0, 0, -20);
	assert.deepEqual([ahead.x, ahead.y, ahead.onScreen], [0, 0, true]);
	// The same as the camera's own projection.
	const camera = new THREE.PerspectiveCamera(60, 16 / 9, 0.1, 1000);
	const point = new THREE.Vector3(5, 2, -20);
	const projected = point.clone().applyMatrix4(camera.projectionMatrix);
	assert.ok(Math.abs(at(5, 2, -20).x - projected.x) < 1e-6 && Math.abs(at(5, 2, -20).y - projected.y) < 1e-6);
	const right = at(100, 0, -20);
	assert.ok(!right.onScreen && right.x > 0.8 && near(right.angle, Math.PI / 2, 0.01));
	const behindLeft = at(-3, 0, 20);
	assert.ok(!behindLeft.onScreen && behindLeft.x < -0.8 && behindLeft.angle < 0);
	const behind = at(0, 0, 20);
	assert.ok(!behind.onScreen && Math.abs(behind.x) > 0.8 && Number.isFinite(behind.angle));
});

test('controls and results come from the game itself', async () => {
	const game = await makeGame({
		entities: [PLAYER, { id: 'c1', transform: { position: [5, 0, 0] }, components: { collectible: { value: 3 } } }],
		rules: { mode: 'collect', time_limit: 60 },
		input: { actions: { move_y: [{ key: 'KeyI' }, { key: 'KeyK', scale: -1 }] } },
	});
	const controls = controlsOf(game);
	assert.ok(controls[0].keys.includes('I') && controls[0].keys.includes('K') && !controls[0].keys.includes('W'), JSON.stringify(controls[0]));
	assert.deepEqual(controlsOf(await makeGame({ entities: [PLAYER] }))[0].keys, ['W', 'A', 'S', 'D']);
	game.vars.set('score', 7);
	seconds(game, 1.5);
	const rows = resultsOf(game);
	assert.deepEqual(rows.map(({ label }) => label), ['Time', 'Score']);
	assert.equal(rows[1].value, '7');
	assert.match(rows[0].value, /^0:01\.[45]/);
});

test('text on the accent colour is always readable; the system stays out of a headless game', () => {
	assert.equal(inkOn('#ffd400'), '#000');
	assert.equal(inkOn('#264515'), '#fff');
	assert.equal(inkOn('tomato'), '#000');
	assert.equal(UiSystem.headless, false);
});
