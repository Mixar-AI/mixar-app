// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// A `sound` belongs to its entity: it is heard only while that is in play.

import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';

import { Component } from '../../src/core/component.js';
import { heard, open, play, press, started, wait } from './page.mjs';

const marker = (id, components = {}, more = {}) => ({ id, transform: { position: [0, 0, 0] }, components, ...more });
const music = { name: 'checkpoint', loop: true, autoplay: true };

let game = null;
let timers = null;
beforeEach((t) => {
	open();
	timers = t.mock.timers;
	timers.enable({ apis: ['setTimeout'] });
});
afterEach(() => game && game.dispose());

/** The game, after the player's first press. */
async function hear(entities, more) {
	game = await play(entities, more);
	press('keydown', true);
	return game;
}
/** Whether anything is heard at any moment of the next `seconds`. */
function hearsWithin(seconds) {
	for (let t = 0; t < seconds; t += 0.05) {
		if (heard()) return true;
		wait(timers, 0.05);
	}
	return false;
}

test('a loop falls silent at once with its entity, stays silent, and comes back with it', async () => {
	for (const spatial of [false, true]) {
		await hear([marker('Radio', { sound: { ...music, spatial } })]);
		const radio = game.find('Radio');
		assert.ok(heard() > 0);
		radio.setActive(false);
		assert.equal(heard(), 0, 'not even the end of the round it was in');
		assert.equal(radio.get('sound').playing, false);
		assert.equal(hearsWithin(5), false);
		radio.setActive(true);
		assert.ok(heard() > 0);
		wait(timers, 5);
		assert.ok(hearsWithin(2), 'and goes on looping');
		game.dispose();
	}
});

test('the same when what it sits on is switched off, unless it was off itself', async () => {
	await hear([marker('Cart'), marker('Radio', { sound: music }, { parent: 'Cart' })]);
	const [cart, radio] = [game.find('Cart'), game.find('Radio')];
	assert.equal(radio.object3d.parent, cart.object3d);
	cart.setActive(false);
	assert.equal(hearsWithin(3), false);
	cart.setActive(true);
	assert.ok(heard() > 0);
	radio.setActive(false);
	cart.setActive(false);
	cart.setActive(true);
	assert.equal(hearsWithin(3), false);
	cart.destroy();
	assert.equal(hearsWithin(3), false);
});

test('destroyed, taken off its entity, or the game put away: silent for good', async () => {
	for (const end of [(entity) => entity.destroy(), (entity) => entity.remove('sound'), () => game.dispose()]) {
		await hear([marker('Radio', { sound: music })]);
		assert.ok(heard() > 0);
		end(game.find('Radio'));
		assert.equal(hearsWithin(5), false);
		if (game.find('Radio')) {
			game.find('Radio').setActive(false);
			game.find('Radio').setActive(true);
			assert.equal(hearsWithin(3), false);
		}
		game.dispose();
	}
});

test('one a script started comes back if it loops; one it stopped, or a single sound cut short, does not', async () => {
	await hear([marker('Alarm', { sound: { name: 'countdown', loop: true } }), marker('Bell', { sound: { name: 'checkpoint' } })]);
	const [alarm, bell] = [game.find('Alarm'), game.find('Bell')];
	const toggle = (entity) => {
		entity.setActive(false);
		assert.equal(heard(), 0);
		entity.setActive(true);
	};
	toggle(alarm);
	assert.equal(heard(), 0, 'it never played');
	alarm.get('sound').play();
	toggle(alarm);
	assert.ok(heard() > 0);
	alarm.get('sound').stop();
	assert.equal(heard(), 0);
	toggle(alarm);
	assert.equal(heard(), 0);
	bell.get('sound').play();
	assert.ok(heard() > 0);
	toggle(bell);
	assert.equal(hearsWithin(3), false);
	bell.get('sound').play();
	assert.ok(heard() > 0, 'and can be played again');
});

test('while it is off: a loop asked for waits, a stop cancels that, a single sound is missed', async () => {
	await hear([marker('Alarm', { sound: { name: 'countdown', loop: true } }), marker('Bell', { sound: { name: 'checkpoint' } })]);
	for (const [id, orders, plays] of [['Alarm', ['play'], true], ['Alarm', ['play', 'stop'], false], ['Bell', ['play'], false]]) {
		const entity = game.find(id);
		entity.setActive(false);
		entity.get('sound').stop();
		for (const order of orders) entity.get('sound')[order]();
		assert.equal(heard(), 0);
		entity.setActive(true);
		assert.equal(heard() > 0, plays, `${id}: ${orders}`);
		entity.get('sound').stop();
	}
});

test('an entity that is off from the start is silent until it is switched on; so is a prefab, whose copies are heard', async () => {
	await hear([marker('Boom', { sound: { name: 'crash', autoplay: true } }, { active: false })]);
	assert.equal(hearsWithin(3), false);
	const copy = game.spawn('Boom');
	copy.setActive(true);
	await new Promise((resolve) => setImmediate(resolve));
	assert.ok(heard() > 0);
	assert.equal(copy.get('sound').playing, true);
	assert.ok(!game.find('Boom').get('sound').playing);
	wait(timers, 3);
	assert.equal(copy.get('sound').playing, false, 'once is once');
	game.find('Boom').setActive(true);
	assert.ok(heard() > 0);
});

test('switched off before the first press: nothing waits to burst out', async () => {
	game = await play([marker('Radio', { sound: music }), marker('Siren', { sound: music })]);
	game.find('Radio').setActive(false);
	game.find('Siren').setActive(false);
	game.find('Siren').setActive(true);
	press('keydown', true);
	const one = heard();
	assert.ok(one > 0);
	game.find('Siren').setActive(false);
	assert.equal(hearsWithin(3), false, 'only the siren played, and only once over');
});

test('a pause keeps a loop back, and what is switched off during it does not come back with the game', async () => {
	await hear([marker('Radio', { sound: music })]);
	game.pause();
	wait(timers, 3);
	started.length = 0;
	wait(timers, 5);
	assert.equal(started.length, 0, 'no new round in a pause');
	game.resume();
	assert.ok(hearsWithin(3), 'it goes on');
	game.pause();
	game.find('Radio').setActive(false);
	game.resume();
	assert.equal(hearsWithin(5), false);
});

test('a file: cut off while it loads or plays, and from its start when its entity is back', async (t) => {
	let arrive = null;
	t.mock.method(globalThis, 'fetch', () => new Promise((resolve) => (arrive = () => resolve({ ok: true, arrayBuffer: async () => new ArrayBuffer(8) }))));
	globalThis.OfflineAudioContext = class {
		decodeAudioData = async () => ({ duration: 30 });
	};
	const settle = () => new Promise((resolve) => setImmediate(resolve));
	await hear([marker('Radio', { sound: { src: 'theme.mp3', loop: true, autoplay: true } })]);
	const radio = game.find('Radio');
	radio.setActive(false);
	arrive();
	await settle();
	assert.equal(started.length, 0, 'it arrived too late');
	radio.setActive(true);
	await settle();
	assert.equal(heard(), 1);
	assert.equal(started[0].loop, true);
	radio.setActive(false);
	assert.equal(heard(), 0);
	radio.setActive(true);
	await settle();
	assert.equal(heard(), 1);
	radio.destroy();
	assert.equal(heard(), 0);
	assert.deepEqual(game.errors, []);
	delete globalThis.OfflineAudioContext;
});

test('the engine of a car that is switched off is not heard', async (t) => {
	class Car extends Component {
		static type = 'vehicle';
		rpm = 3000;
		speed = 20;
	}
	await hear([marker('Car', {}, { tags: ['player'], components: {} })]);
	game.registry.registerComponent(Car);
	const car = game.player;
	car.add('vehicle');
	const levels = [];
	game.frame(1 / 60);
	const { _engine: engine } = game.audio;
	t.mock.method(engine, 'update', (vehicle, throttle, on) => levels.push(on));
	game.frame(1 / 60);
	car.setActive(false);
	game.frame(1 / 60);
	car.setActive(true);
	game.frame(1 / 60);
	assert.deepEqual(levels, [true, false, true]);
});
