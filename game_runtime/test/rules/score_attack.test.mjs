// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/** Games that are over when the time is, for a best score, and games nobody has a body in. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { install as installCamera } from '../../src/camera/index.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { makeStorage } from '../../src/core/storage.js';
import { install as installInput } from '../../src/input/index.js';
import { install as installRules } from '../../src/rules/index.js';
import { PLAYER, events, makeGame, seconds } from '../gameplay/fixtures.mjs';

const ATTACK = { mode: 'free', time_limit: 2, on_time_up: 'win' };
const last = (game) => events(game, 'state').at(-1);

/** A browser that remembers, and plays one game to a score after another. */
function browser() {
	const kept = new Map();
	const storage = { get: (name, fallback) => kept.get(name) ?? fallback, set: (name, value) => kept.set(name, value) };
	const play = async (score, rules = ATTACK, entities = []) => {
		const game = await makeGame({ rules, entities }, { storage });
		game.vars.set(rules.var || 'score', score);
		if (game.state === 'playing') seconds(game, 3);
		return game;
	};
	return { kept, storage, play };
}

test('time running out ends a score attack as won, with "Time\'s up"', async () => {
	const game = await makeGame({ rules: ATTACK });
	game.vars.add('score', 7);
	seconds(game, 1.9);
	assert.equal(game.state, 'playing');
	seconds(game, 0.2);
	assert.deepEqual([game.state, last(game).message, last(game).reason], ['won', "Time's up", 'time']);
	assert.equal(game.vars.get('score'), 7);
	assert.deepEqual(game.errors, []);
});

test('what the end of the time is, mode by mode', async () => {
	const ends = async (rules) => {
		const game = await makeGame({ rules: { time_limit: 1, ...rules }, entities: [PLAYER, { id: 'Coin', components: { collectible: {} } }] });
		seconds(game, 1.5);
		return [game.state, last(game).message];
	};
	for (const mode of ['free', 'collect', 'reach_goal']) {
		assert.deepEqual(await ends({ mode }), ['lost', 'Out of time'], mode);
		assert.deepEqual(await ends({ mode, on_time_up: 'win' }), ['won', "Time's up"], mode);
		assert.deepEqual(await ends({ mode, on_time_up: 'lose' }), ['lost', 'Out of time'], mode);
	}
	assert.equal((await ends({ mode: 'survive' }))[0], 'won');
});

test('a target score ends a score attack before its time', async () => {
	const game = await makeGame({ rules: { ...ATTACK, target_score: 3 } });
	game.vars.set('score', 3);
	assert.equal(game.state, 'won');
	assert.equal(last(game).reason, 'score');
});

test('the best score stays in this browser', async () => {
	const { kept, play } = browser();
	const first = await play(5);
	assert.deepEqual([first.vars.get('best_score'), first.rules.best, first.rules.isBest], [5, 5, true]);
	const worse = await play(3);
	assert.deepEqual([worse.vars.get('best_score'), worse.rules.best, worse.rules.isBest], [5, 5, false]);
	const same = await play(5);
	assert.equal(same.rules.isBest, false, 'as good is not better');
	const better = await play(8);
	assert.deepEqual([better.vars.get('best_score'), better.rules.isBest, kept.get('best_score')], [8, true, 8]);
});

test('the score to beat is there from the start, and again in the next game', async () => {
	const { storage, play } = browser();
	await play(5);
	const game = await makeGame({ rules: ATTACK }, { storage });
	assert.deepEqual([game.vars.get('best_score'), game.rules.isBest], [5, false]);
	game.vars.set('score', 9);
	assert.equal(game.vars.get('best_score'), 5, 'not before the end');
	seconds(game, 3);
	assert.equal(game.vars.get('best_score'), 9);
	const next = await makeGame({ rules: ATTACK }, { storage });
	assert.deepEqual([next.vars.get('score'), next.vars.get('best_score'), next.rules.isBest], [0, 9, false]);
});

test('a lost game counts too, with what its last actions add; nothing scored is no best', async () => {
	const { kept, play } = browser();
	const zero = await play(0);
	assert.deepEqual([zero.state, zero.vars.get('best_score'), zero.rules.best, zero.rules.isBest, kept.size], ['won', 0, null, false, 0]);
	const lost = await play(2, { mode: 'free', time_limit: 1, on_lose: [{ do: 'add_score', value: 10 }] });
	assert.deepEqual([lost.state, lost.vars.get('best_score')], ['lost', 12]);
});

test('the best is of the variable the game counts', async () => {
	const game = await browser().play(40, { ...ATTACK, var: 'gold' });
	assert.deepEqual([game.vars.get('gold'), game.vars.get('score'), game.vars.get('best_score')], [40, 0, 40]);
});

test('a race keeps its lap, not a score', async () => {
	const { kept, storage } = browser();
	const gate = (index) => ({ id: `Gate${index}`, components: { checkpoint: { index } } });
	const game = await makeGame({ rules: { mode: 'race', countdown: 0 }, entities: [PLAYER, gate(0), gate(1)] }, { storage });
	game.vars.set('score', 50);
	game.win();
	assert.deepEqual([game.vars.has('best_score'), game.rules.best, kept.size], [false, null, 0]);
});

test('without storage, or with a browser that refuses it, a best score lasts as long as the page', async () => {
	const none = await makeGame({ rules: ATTACK });
	none.vars.set('score', 4);
	seconds(none, 3);
	assert.deepEqual([none.vars.get('best_score'), none.errors], [4, []]);

	const before = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
	Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('SecurityError'); } });
	try {
		const storage = makeStorage('/play/private');
		for (const [score, best] of [[4, 4], [2, 4]]) {
			const game = await makeGame({ rules: ATTACK }, { storage });
			game.vars.set('score', score);
			seconds(game, 3);
			assert.deepEqual([game.vars.get('best_score'), game.errors], [best, []]);
		}
	} finally {
		if (before) Object.defineProperty(globalThis, 'localStorage', before);
		else delete globalThis.localStorage;
	}
	assert.equal((await makeGame({ rules: ATTACK }, { storage: { get: () => 'junk', set() {} } })).vars.get('best_score'), 0);
});

test('a game with no player plays, and what is about a player does nothing', async () => {
	const everything = [{ do: 'respawn' }, { do: 'respawn', target: 'player' }, { do: 'teleport', target: 'player', to: [0, 1, 0] }, { do: 'add_score' }];
	const game = await makeGame({
		player: null,
		rules: { ...ATTACK, lives: 3, fall_y: 5 },
		entities: [
			{ id: 'Duck', tags: ['target'], components: { body: {} } },
			{ id: 'Start', components: { spawn: {} } },
			{ id: 'Zone', components: { trigger: { on_enter: everything } } },
		],
	});
	assert.equal(game.player, null);
	game.runActions(everything);
	game.rules.respawn();
	game.rules.loseLife();
	game.input.setVirtual('reset', 1);
	seconds(game, 0.5);
	assert.deepEqual([game.state, game.vars.get('lives'), game.vars.get('score')], ['playing', 3, 1]);
	assert.deepEqual([events(game, 'respawn').length, game.physics.teleports], [0, []]);
	seconds(game, 2);
	assert.equal(game.state, 'won');
	assert.equal(game.vars.get('best_score'), 1);
	assert.equal(game.rules.timeLeft, 0, 'not a rounding error more');
	assert.deepEqual(game.errors, []);
});

test('with no player a target that is shot down can still put itself back', async () => {
	const back = { health: { max: 2, on_zero: [{ do: 'respawn' }, { do: 'add_score' }] } };
	const game = await makeGame({ player: null, rules: ATTACK, entities: [{ id: 'Duck', transform: { position: [1, 0, 0] }, components: back }, { id: 'Hammer' }] });
	const duck = game.find('Duck');
	duck.position.x = 4;
	duck.get('health').damage(2);
	duck.position.x = 7;
	duck.get('health').damage(2, game.find('Hammer'));
	assert.deepEqual(events(game, 'respawn').map(({ entity }) => entity.id), ['Duck', 'Duck']);
	assert.deepEqual([duck.position.x, duck.get('health').value, game.vars.get('score'), game.errors], [1, 2, 2, []]);
	game.runActions([{ do: 'respawn' }], { entity: duck });
	assert.equal(game.errors.length, 1, 'whom it means is not clear, and that is said');
});

test('a target that is not there is still an error, with a player or without', async () => {
	for (const entities of [[], [PLAYER]]) {
		const game = await makeGame({ entities });
		game.runActions([{ do: 'respawn', target: 'Duk' }]);
		assert.match(String(game.errors[0]?.message ?? game.errors[0]), /Duk/);
	}
});

test('with no player the camera stands where it was put, or looks at the scene', async () => {
	for (const [camera, mode] of [[{ mode: 'fixed', node: 'Camera' }, 'fixed'], [undefined, 'orbit']]) {
		const registry = new Registry();
		installInput(registry);
		installRules(registry);
		installCamera(registry);
		const eye = new THREE.PerspectiveCamera(40);
		eye.position.set(0, 2, 9);
		const manifest = { format: 'mixar.game/1', player: null, rules: ATTACK, entities: [{ id: 'Duck', tags: ['target'] }], ...(camera ? { camera } : {}) };
		const game = new Game(manifest, { registry, scene: new THREE.Scene(), platform: { nodes: new Map([['Camera', eye]]), cameras: [eye] } });
		await game.init();
		game.start();
		for (let i = 0; i < 150; i++) game.frame(1 / 60);
		assert.deepEqual([game.camera.mode, game.state, game.errors], [mode, 'won', []]);
		if (mode === 'fixed') assert.deepEqual(game.camera.active.position.toArray(), [0, 2, 9]);
	}
});
