// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { Pointer, STICK_RATE } from '../../src/input/pointer.js';
import { touchLayout } from '../../src/input/touch.js';
import { controlsOf } from '../../src/ui/format.js';
import { UI_CSS } from '../../src/ui/styles.js';
import { PLAYER, makeGame as headless } from '../gameplay/fixtures.mjs';
import { makeGame, makeView } from './view.mjs';

let view;
before(() => (view = makeView()));
after(() => view.restore());

const AIM = { input: { pointer: 'aim' } };
const WALKER = { id: 'Man', tags: ['player'], primitive: { shape: 'box', size: [0.6, 1.8, 0.6] }, transform: { position: [0, 0.9, 0] } };
const near = (a, b, by = 1e-9) => assert.ok(Math.abs(a - b) <= by, `${a} is not ${b}`);
const frames = (game, count) => {
	for (let i = 0; i < count; i++) game.frame(1 / 60);
};
const finger = (id = 7) => ({ pointerType: 'touch', pointerId: id });

test('a place on the page is a place in the view: x right, y up, -1 to 1, held at the edge', () => {
	const box = { left: 10, top: 20, width: 200, height: 100 };
	const pointer = new Pointer();
	assert.deepEqual(pointer.read(), { x: 0, y: 0, inside: false });
	pointer.moveTo(500, 500, box, 'mouse');
	assert.equal(pointer.inside, false, 'it has not been over the view');
	pointer.moveTo(10, 20, box, 'mouse');
	assert.deepEqual(pointer.read(), { x: -1, y: 1, inside: true });
	pointer.moveTo(110, 70, box, 'mouse');
	assert.deepEqual(pointer.read(), { x: 0, y: 0, inside: true });
	pointer.moveTo(160, 95, box, 'mouse');
	assert.deepEqual(pointer.read(), { x: 0.5, y: -0.5, inside: true });
	pointer.moveTo(900, 95, box, 'mouse');
	assert.deepEqual(pointer.read(), { x: 1, y: -0.5, inside: true });
	pointer.moveTo(0, 0, { left: 0, top: 0, width: 0, height: 0 }, 'mouse');
	assert.deepEqual(pointer.read(), { x: 1, y: -0.5, inside: true }, 'a view with no size says nothing');
	assert.deepEqual(pointer.read(true), { x: 0, y: 0, inside: true }, 'a captured mouse is in the middle');
});

test('code points where it likes until it gives the pointer back; it works with no screen', async () => {
	const { input } = await headless({ entities: [] });
	assert.deepEqual(input.pointer, { x: 0, y: 0, inside: false });
	assert.equal('pointer' in input.snapshot(), false);
	input.setPointer(0.25, -4);
	assert.deepEqual(input.pointer, { x: 0.25, y: -1, inside: true });
	assert.deepEqual(input.snapshot().pointer, { x: 0.25, y: -1, inside: true });
	input.setPointer(null);
	assert.deepEqual(input.pointer, { x: 0, y: 0, inside: false });
});

test('the mouse moves the pointer in any game, code wins over it, and it is where the mouse is afterwards', async () => {
	const game = await makeGame(view);
	view.at('pointermove', 0.5, 0.25);
	assert.deepEqual(game.input.pointer, { x: 0.5, y: 0.25, inside: true });
	game.input.setPointer(-0.5, -0.5);
	view.at('pointermove', 0.75, 0.5);
	assert.deepEqual(game.input.pointer, { x: -0.5, y: -0.5, inside: true });
	game.input.setPointer(null);
	assert.deepEqual(game.input.pointer, { x: 0.75, y: 0.5, inside: true });
	// Over a menu it is over the view as well: play may begin with no move after the click on Play.
	view.at('pointermove', 0, -0.5, { over: false });
	assert.deepEqual(game.input.pointer, { x: 0, y: -0.5, inside: true });
	game.dispose();
});

test('a game that aims never captures the mouse, whatever the camera, and dragging does not turn the view', async () => {
	for (const mode of ['first_person', 'third_person', 'orbit']) {
		const game = await makeGame(view, { ...AIM, entities: [WALKER], camera: { mode } });
		view.canvas.asked = 0;
		frames(game, 5);
		const before = game.camera.active.quaternion.clone();
		game.input.capturePointer(); // the overlay asks as play starts
		view.at('pointerdown', 0, 0);
		for (let i = 1; i <= 10; i++) view.at('pointermove', i / 12, i / 20, { movementX: 30, movementY: 10 });
		frames(game, 5);
		game.camera.setMode(mode === 'orbit' ? 'first_person' : 'orbit', { cut: true });
		game.camera.setMode(mode, { cut: true });
		view.at('pointerup', 0.8, 0.5);
		frames(game, 5);
		assert.equal(view.canvas.asked, 0, mode);
		assert.equal(game.input.pointerMode, 'aim');
		assert.ok(game.camera.active.quaternion.angleTo(before) < 1e-6, `${mode} turned by ${game.camera.active.quaternion.angleTo(before)}`);
		game.dispose();
	}
});

test('without "aim" it is as it was: a click captures, the pointer is then the middle, and a drag turns', async () => {
	const inside = await makeGame(view, { entities: [WALKER], camera: { mode: 'first_person' } });
	document.exitPointerLock(); // the start had it already
	view.canvas.asked = 0;
	inside.resume();
	view.at('pointermove', 0.5, 0.5);
	assert.equal(inside.input.pointer.x, 0.5);
	view.at('pointerdown', 0.5, 0.5);
	assert.ok(view.canvas.asked > 0 && inside.input.devices.locked);
	assert.deepEqual(inside.input.pointer, { x: 0, y: 0, inside: true });
	inside.dispose();
	const round = await makeGame(view, { entities: [WALKER], camera: { mode: 'orbit', auto: 0 } });
	frames(round, 2);
	const before = round.camera.active.quaternion.clone();
	view.at('pointerdown', 0, 0);
	view.at('pointermove', 0.5, 0);
	view.at('pointerup', 0.5, 0);
	frames(round, 2);
	assert.ok(round.camera.active.quaternion.angleTo(before) > 0.1);
	assert.notEqual(view.canvas.style.cursor, 'crosshair');
	round.dispose();
});

test('a left click fires where it is, and holding it holds fire', async () => {
	const game = await makeGame(view, AIM);
	view.at('pointerdown', -0.5, 0.5); // the first the game hears of the mouse
	game.step(1);
	assert.deepEqual([game.input.pressed('fire'), game.input.down('fire')], [true, true]);
	assert.deepEqual(game.input.pointer, { x: -0.5, y: 0.5, inside: true });
	game.step(1);
	assert.deepEqual([game.input.pressed('fire'), game.input.down('fire')], [false, true]);
	view.at('pointerup', -0.5, 0.5, { over: false }); // let go outside the game
	game.step(1);
	assert.equal(game.input.down('fire'), false);
	game.dispose();
});

test('a tap points and fires for one step, however short it is and whatever fire is bound to', async () => {
	for (const actions of [{}, { fire: { keys: ['KeyF'] } }]) {
		const game = await makeGame(view, { input: { pointer: 'aim', actions } });
		view.at('pointerdown', 0.5, -0.5, finger());
		view.at('pointerup', 0.5, -0.5, finger());
		game.step(1);
		assert.deepEqual([game.input.pressed('fire'), game.input.axis('fire')], [true, 1]);
		assert.deepEqual(game.input.pointer, { x: 0.5, y: -0.5, inside: true });
		game.step(1);
		assert.deepEqual([game.input.pressed('fire'), game.input.down('fire'), game.input.released('fire')], [false, false, true]);
		// A second tap in the very next step is a second shot.
		view.at('pointerdown', -0.5, 0, finger(8));
		game.step(1);
		assert.equal(game.input.pressed('fire'), true);
		view.at('pointerdown', 0, 0, finger(9));
		game.step(1);
		assert.equal(game.input.pressed('fire'), true);
		// The finger that went down last points; a drag does not fire.
		view.at('pointermove', 0.25, 0.25, finger(9));
		view.at('pointermove', -1, -1, finger(8));
		game.step(1);
		assert.deepEqual([game.input.pointer.x, game.input.pressed('fire')], [0.25, false]);
		game.dispose();
	}
	const looks = await makeGame(view);
	view.at('pointerdown', 0, 0, finger());
	looks.step(1);
	assert.equal(looks.input.down('fire'), false, 'in other games a finger on the view looks round');
	looks.dispose();
});

test('the tap that starts the game is not a shot', async () => {
	const game = await makeGame(view, AIM, { start: false });
	view.at('pointerdown', 0, 0, finger());
	game.start();
	game.step(1);
	assert.equal(game.input.pressed('fire'), false);
	game.dispose();
});

test('the right stick moves the pointer and not the view, and a crosshair is drawn for it', async () => {
	const game = await makeGame(view, { ...AIM, entities: [WALKER], camera: { mode: 'third_person' } });
	frames(game, 5);
	assert.equal(view.canvas.style.cursor, 'crosshair');
	const reticle = () => view.container.find('mx-reticle');
	assert.equal(reticle(), null, 'the mouse has the browser\'s own');
	const before = game.camera.active.quaternion.clone();
	game.input.setVirtual('look_x', 1);
	game.input.setVirtual('look_y', 1);
	game.step(60);
	const { x, y, inside } = game.input.pointer;
	near(y, STICK_RATE / 2, 1e-6);
	near(x, STICK_RATE / 4, 1e-6); // the view is twice as wide as high: the same way on the screen
	assert.equal(inside, true);
	game.frame(1 / 60);
	assert.ok(game.camera.active.quaternion.angleTo(before) < 1e-6);
	assert.equal(reticle().hidden, false);
	assert.equal(view.canvas.style.cursor, 'none');
	near(parseFloat(reticle().style.left), (game.input.pointer.x + 1) * 50, 1e-9);
	game.step(600);
	assert.deepEqual(game.input.pointer, { x: 1, y: 1, inside: true });
	game.input.setVirtual('look_x', null);
	game.input.setVirtual('look_y', null);
	view.at('pointermove', 0.5, 0.5);
	game.frame(1 / 60);
	assert.equal(reticle().hidden, true, 'the mouse is back');
	assert.equal(view.canvas.style.cursor, 'crosshair');
	game.dispose();
	assert.deepEqual([view.canvas.style.cursor, reticle()], ['', null], 'the next game on this page starts clean');
});

test('with no camera chosen the view of a game that aims stands still', async () => {
	const target = { id: 'Duck', primitive: { shape: 'box', size: [1, 1, 1] } };
	const turned = async (manifest) => {
		const game = await makeGame(view, { entities: [target], ...manifest });
		game.frame(1 / 60);
		const from = game.camera.active.position.clone();
		frames(game, 60);
		const moved = game.camera.active.position.distanceTo(from);
		game.dispose();
		return moved;
	};
	assert.ok((await turned({})) > 0.05);
	assert.equal(await turned(AIM), 0);
	assert.ok((await turned({ ...AIM, camera: { mode: 'orbit', auto: 0.3 } })) > 0.05, 'unless it asks for it');
});

test('what the player is told: the mouse aims, the click shoots, and no driving where there is nothing to drive', async () => {
	const told = async (manifest) => controlsOf(await headless(manifest)).map(({ keys, does }) => `${keys.join(' ')}: ${does}`);
	assert.deepEqual(await told({ ...AIM, player: null, entities: [] }), ['Mouse: Aim', 'Click: Shoot']);
	assert.deepEqual(await told({ player: null, entities: [] }), []);
	assert.deepEqual((await told({ ...AIM, entities: [{ ...PLAYER, components: { vehicle: {} } }] })).slice(0, 3), ['Mouse: Aim', 'Click: Shoot', 'W S: Drive']);
	assert.deepEqual(await told({ input: { pointer: 'aim', actions: { fire: { keys: ['KeyF'] } } }, player: null, entities: [] }), ['Mouse: Aim', 'F: Shoot']);
	const own = [{ keys: ['Mouse'], does: 'Point' }];
	assert.deepEqual(await told({ ...AIM, player: null, entities: [], hud: { controls: own } }), ['Mouse: Point']);
	assert.deepEqual(await told({ player: null, entities: [], hud: { controls: own } }), ['Mouse: Point']);
	const walking = await headless({ ...AIM, entities: [PLAYER] });
	walking.player.components.set('character', {});
	const rows = controlsOf(walking).map(({ does }) => does);
	assert.deepEqual([rows.slice(0, 3), rows.includes('Look')], [['Aim', 'Shoot', 'Move'], false]);
});

test('on a touch screen: no pads without a player, and the hint says to tap', async () => {
	const game = await makeGame(view, AIM);
	assert.deepEqual(touchLayout(game), { layout: 'none', buttons: [] });
	const hint = view.container.find('mx-hint');
	assert.ok(hint.find('mx-keys') && hint.find('mx-tap').textContent === 'Tap to shoot');
	view.at('pointerdown', 0, 0, finger());
	assert.ok(view.container.find('mx-touch'));
	assert.deepEqual([view.container.find('mx-stick'), view.container.find('mx-throttle')], [null, null]);
	const moved = (one) => {
		one.frame(1 / 60);
		const { classList } = view.container.find('mx-ui');
		return [classList.contains('mx-touching'), classList.contains('mx-pads')];
	};
	assert.deepEqual(moved(game), [true, false], 'the hint stays at the bottom, off the targets');
	game.dispose();
	assert.match(UI_CSS, /\.mx-ui:not\(\.mx-touching\) \.mx-tap \{ display: none; \}/);
	const plain = await makeGame(view, { entities: [WALKER] });
	assert.equal(view.container.find('mx-tap'), null);
	assert.deepEqual(moved(plain), [false, false]);
	view.at('pointerdown', 0, 0, finger());
	assert.deepEqual(moved(plain), [true, true], 'over the thumbs');
	plain.dispose();
});
