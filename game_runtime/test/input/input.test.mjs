// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { DEFAULT_BINDINGS, deadZone, normaliseBindings, readBindings } from '../../src/input/bindings.js';
import { steerAt, stickAt, touchLayout } from '../../src/input/touch.js';
import { PLAYER, makeGame } from '../gameplay/fixtures.mjs';

const bindings = (name) => normaliseBindings(DEFAULT_BINDINGS[name]);
const pad = (buttons = {}, axes = []) => ({ buttons: Object.assign([], Object.fromEntries(Object.entries(buttons).map(([i, value]) => [i, { value }]))), axes });

test('the standard actions read keys, sticks and triggers with the contract\'s signs', () => {
	const keys = (...codes) => new Set(codes);
	assert.equal(readBindings(bindings('steer'), keys('KeyA'), null), 1);
	assert.equal(readBindings(bindings('steer'), keys('ArrowRight'), null), -1);
	assert.equal(readBindings(bindings('steer'), keys('KeyA', 'KeyD'), null), 0);
	assert.equal(readBindings(bindings('move_x'), keys('KeyD'), null), 1);
	assert.equal(readBindings(bindings('move_y'), keys('KeyW'), null), 1);
	assert.equal(readBindings(bindings('throttle'), keys('KeyW', 'ArrowUp'), null), 1);
	// Stick left is -1 on the gamepad, and left is positive steer.
	assert.equal(readBindings(bindings('steer'), keys(), pad({}, [-1])), 1);
	assert.equal(readBindings(bindings('move_y'), keys(), pad({}, [0, -1])), 1);
	const half = readBindings(bindings('throttle'), keys(), pad({ 7: 0.5 }));
	assert.ok(half > 0.4 && half < 0.5);
	assert.equal(deadZone(0.1), 0);
	assert.equal(deadZone(-1), -1);
});

test('one push of a stick is one menu press, in that direction only', async () => {
	const menu = ['menu_up', 'menu_down', 'menu_left', 'menu_right'];
	for (const [name, axes] of Object.entries({ menu_up: [0, -1], menu_down: [0, 1], menu_left: [-1, 0], menu_right: [1, 0] })) {
		const game = await makeGame({ entities: [PLAYER] });
		game.input._gamepad = () => pad({}, axes);
		game.step(1);
		assert.deepEqual(menu.filter((action) => game.input.pressed(action)), [name]);
	}
	// The D-pad and the stick held apart do not cancel each other's press.
	assert.equal(readBindings(bindings('menu_up'), new Set(), pad({ 12: 1 }, [0, 1])), 1);
});

test('a virtual press is one edge down and one edge up, each for one fixed step', async () => {
	const game = await makeGame({ entities: [PLAYER] });
	const { input } = game;
	input.setVirtual('jump', 1);
	game.step(1);
	assert.deepEqual([input.down('jump'), input.pressed('jump'), input.released('jump')], [true, true, false]);
	game.step(1);
	assert.deepEqual([input.down('jump'), input.pressed('jump')], [true, false]);
	input.setVirtual('jump', null);
	game.step(1);
	assert.deepEqual([input.down('jump'), input.released('jump')], [false, true]);
	game.step(1);
	assert.equal(input.released('jump'), false);
});

test('a key tapped between two steps still counts once, and so does a quick second tap', async () => {
	const game = await makeGame({ entities: [PLAYER] });
	const { input } = game;
	input.press('Space');
	input.release('Space');
	game.step(1);
	assert.equal(input.pressed('jump'), true);
	game.step(1);
	assert.deepEqual([input.pressed('jump'), input.released('jump')], [false, true]);
	input.press('Space');
	game.step(1);
	input.release('Space');
	input.press('Space');
	game.step(1);
	assert.equal(input.pressed('jump'), true);
});

test('a frame hook sees each press once, however many steps the frame ran', async () => {
	const game = await makeGame({ entities: [PLAYER] });
	const { input } = game;
	let seen = 0;
	const count = (dt) => {
		game.frame(dt);
		if (input.pressed('jump')) seen += 1;
	};
	input.press('Space');
	count(1 / 1000); // no step fits in this frame
	assert.equal(seen, 0);
	count(1 / 30); // four steps
	count(1 / 30);
	assert.equal(seen, 1);
});

test('a virtual value wins over the devices until it is given back', async () => {
	const game = await makeGame({ entities: [PLAYER] });
	const { input } = game;
	input.press('KeyW');
	input.setVirtual('throttle', 0.25);
	game.step(1);
	assert.equal(input.axis('throttle'), 0.25);
	input.setVirtual('throttle', null);
	game.step(1);
	assert.equal(input.axis('throttle'), 1);
	input.releaseAll();
	game.step(1);
	assert.equal(input.axis('throttle'), 0);
});

test('the press that closes a menu is not a press in the game', async () => {
	const game = await makeGame({ entities: [PLAYER] }, { start: false });
	const { input } = game;
	input.press('Space');
	input.press('KeyW');
	game.start();
	game.step(1);
	assert.equal(input.pressed('jump'), false);
	assert.equal(input.axis('throttle'), 1);
	game.pause();
	input.press('Escape');
	game.frame(1 / 60);
	assert.equal(input.pressed('pause'), true);
	game.resume();
	game.step(1);
	assert.equal(input.pressed('pause'), false);
});

test('a held player gets nothing but the handbrake, even from a virtual throttle; consume lasts until release', async () => {
	const game = await makeGame({ entities: [PLAYER] });
	const { input } = game;
	input.setVirtual('throttle', 1);
	input.setVirtual('camera', 1);
	input.hold(true);
	game.step(1);
	assert.deepEqual([input.axis('throttle'), input.axis('handbrake'), input.pressed('camera')], [0, 1, true]);
	input.hold(false);
	assert.deepEqual([input.axis('throttle'), input.axis('handbrake')], [1, 0]);
	input.setVirtual('interact', 1);
	game.step(1);
	assert.equal(input.pressed('interact'), true);
	input.consume('interact');
	assert.deepEqual([input.pressed('interact'), input.down('interact')], [false, false]);
	game.step(2);
	assert.equal(input.down('interact'), false);
	input.setVirtual('interact', 0);
	game.step(1);
	input.setVirtual('interact', 1);
	game.step(1);
	assert.equal(input.pressed('interact'), true);
});

test('a manifest replaces an action\'s bindings and adds its own actions', async () => {
	const game = await makeGame({
		entities: [PLAYER],
		input: { actions: { jump: { keys: ['KeyK'] }, honk: 'KeyH', lean: [{ keys: ['KeyQ'], scale: -1 }, { keys: ['KeyE'] }] } },
	});
	const { input } = game;
	for (const code of ['Space', 'KeyH', 'KeyQ']) input.press(code);
	game.step(1);
	assert.deepEqual([input.down('jump'), input.pressed('honk'), input.axis('lean')], [false, true, -1]);
	assert.equal(input.isBound('KeyK'), true);
	assert.equal(input.axis('nothing_like_it'), 0);
});

test('mouse movement turns the view by the same angle at any frame rate', async () => {
	const game = await makeGame({ entities: [PLAYER] });
	const { input } = game;
	const turn = (dt) => {
		input.addLook(100, 0);
		game.frame(dt);
		return input.axis('look_x') * dt;
	};
	assert.ok(Math.abs(turn(1 / 30) - turn(1 / 144)) < 1e-9);
	game.frame(1 / 60);
	assert.equal(input.axis('look_x'), 0);
});

test('touch: the steering pad, the stick and the layout for the player', async () => {
	assert.equal(steerAt(100, 200), 0);
	assert.equal(steerAt(0, 200), 1);
	assert.equal(steerAt(200, 200), -1);
	assert.deepEqual(stickAt(0, 0, 50), { x: 0, y: 0, run: 0 });
	assert.deepEqual(stickAt(0, -50, 50), { x: 0, y: 1, run: 1 });
	const car = await makeGame({ entities: [{ ...PLAYER, components: { vehicle: {} } }] });
	assert.equal(touchLayout(car).layout, 'vehicle');
	const other = await makeGame({ entities: [PLAYER], input: { touch: { buttons: ['jump', 'fire'] } } });
	assert.deepEqual(touchLayout(other), { layout: 'stick', buttons: ['jump', 'fire'] });
});
