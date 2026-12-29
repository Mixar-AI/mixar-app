// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { engineMix, slideOf } from '../../src/audio/engine.js';
import { AudioSystem, install as installAudio } from '../../src/audio/index.js';
import { SOUNDS, lengthOf } from '../../src/audio/synth.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { impactOf } from '../../src/gameplay/impact.js';

const quiet = async (fn) => {
	const { error } = console;
	console.error = () => {};
	try {
		return await fn();
	} finally {
		console.error = error;
	}
};

test('every sound the engine plays exists, is short and never deafening', () => {
	for (const name of ['pickup', 'checkpoint', 'win', 'lose', 'click', 'crash', 'countdown', 'go', 'hit']) assert.ok(SOUNDS[name], name);
	for (const [name, recipe] of Object.entries(SOUNDS)) {
		assert.ok(lengthOf(recipe) < 2, name);
		for (const part of recipe) {
			assert.ok(part.wave || part.filter, name);
			assert.ok(part.gain > 0 && part.gain <= 0.7 && part.long > 0 && part.from > 0, name);
		}
	}
	assert.ok(lengthOf(SOUNDS.click) < 0.1);
});

test('the engine rises with the revs and opens up under load', () => {
	// Four cylinders fire twice a turn.
	assert.equal(engineMix(3000, 0).pitch, 100);
	const idle = engineMix(1100, 0, 7200);
	const coast = engineMix(6000, 0, 7200);
	const pull = engineMix(6000, 1, 7200);
	assert.ok(coast.pitch > idle.pitch);
	assert.ok(pull.level > coast.level && pull.cutoff > coast.cutoff && pull.breath > coast.breath);
	assert.ok(idle.level > 0.03, 'an idling car is heard');
	assert.ok(pull.level < 0.35 && pull.cutoff < 4000, 'never harsh');
	assert.ok(Number.isFinite(engineMix(0, 0).pitch));
});

test('tyres are silent while they grip and while the car stands', () => {
	assert.equal(slideOf({ slip: 0.8, speed: 30 }), 0);
	assert.ok(slideOf({ slip: 1.8, speed: 30 }) > 0.3);
	assert.equal(slideOf({ slip: 5, speed: 40 }), 1);
	assert.equal(slideOf({ slip: 5, speed: 0 }), 0);
	assert.equal(slideOf({ speed: 30 }), 0);
	assert.equal(slideOf(null), 0);
});

test('a knock is quiet and a crash is not, whatever the thing weighs', () => {
	const thing = (mass) => ({ body: { mass: () => mass }, get: () => null, has: () => false });
	const car = thing(1300);
	const cone = thing(3);
	assert.equal(impactOf({ impulse: 600, entity: car }), 0);
	assert.ok(impactOf({ impulse: 1300 * 5, entity: car }) > 0.3);
	assert.equal(impactOf({ impulse: 1300 * 20, entity: car }), 1);
	assert.ok(impactOf({ impulse: 30, entity: cone, other: car }) > 0.5);
	assert.ok(impactOf({ impulse: 30, entity: car, other: cone }) === 0);
});

async function make(manifest, storage = null) {
	const registry = new Registry();
	installAudio(registry);
	const game = new Game({ format: 'mixar.game/1', ...manifest }, { registry, platform: { storage } });
	await game.init();
	return game;
}

test('the volume is the player\'s, then the game\'s, then 0.8', async () => {
	const kept = { get: (name, fallback) => (name === 'volume' ? 0.3 : fallback), set() {} };
	const settings = { audio: { volume: 0.5 } };
	assert.equal((await make({ settings }, kept)).audio.volume, 0.3);
	assert.equal((await make({ settings })).audio.volume, 0.5);
	const game = await make({});
	assert.equal(game.audio.volume, 0.8);
	game.audio.setVolume(4);
	assert.equal(game.audio.volume, 1);
	game.audio.setVolume('x');
	assert.equal(game.audio.volume, 0);
	assert.equal(AudioSystem.headless, false);
});

test('before the first click a sound is no error, but a name that does not exist is', async () => {
	const game = await make({});
	game.audio.play('pickup');
	game.audio.play('');
	assert.deepEqual(game.errors, []);
	await quiet(() => game.audio.play('pickpu'));
	assert.match(game.errors[0].message, /no sound "pickpu" \(pickup, checkpoint/);
	game.start();
	for (let i = 0; i < 5; i++) game.frame(1 / 60);
	assert.equal(game.errors.length, 1);
	game.dispose();
});

test('the sound component waits for sound to be possible, and says what is wrong with it', async () => {
	const game = await make({ entities: [
		{ id: 'bell', components: { sound: { name: 'checkpoint', autoplay: true } } },
		{ id: 'quiet', components: { sound: { name: 'win' } } },
	] });
	game.start();
	game.frame(1 / 60);
	const bell = game.find('bell').get('sound');
	assert.equal(bell.playing, true);
	assert.equal(game.find('quiet').get('sound').playing, false);
	bell.stop();
	assert.equal(bell.playing, false);
	game.destroy(game.find('bell'));
	assert.deepEqual(game.errors, []);
	await quiet(async () => {
		const bad = await make({ entities: [{ id: 'a', components: { sound: {} } }, { id: 'b', components: { sound: { name: 'boing' } } }] });
		assert.match(bad.errors[0].message, /needs a `name`/);
		assert.match(bad.errors[1].message, /no built-in sound "boing"/);
	});
});
