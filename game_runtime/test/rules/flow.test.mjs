// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// A whole game, from the title to "Play again" and round once more, with every system the engine has.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Behaviour, Game, normalizeManifest } from '../../src/index.js';

const LIMIT = { timeout: 20_000 };
const at = (x, y, z) => ({ transform: { position: [x, y, z] } });
const GATE = [4, 2, 1];

/** Keeps count of what it hears, as a game's own script does. */
class Diary extends Behaviour {
	start() {
		this.heard = [];
		for (const name of ['collected', 'checkpoint', 'respawn', 'state']) this.game.on(name, ({ state }) => this.heard.push(state || name));
	}
	onTriggerExit({ trigger }) {
		this.heard.push(`left ${trigger.id}`);
	}
}

/** A walker on a straight course: a coin, a pit, a gate it's sent back to, a lift, and a goal at the end. */
const MANIFEST = {
	format: 'mixar.game/1',
	title: 'There and back',
	player: 'Hero',
	rules: { mode: 'race', laps: 1, countdown: 1, time_limit: 40, lives: 2, on_win: [{ do: 'add_var', name: 'cheers' }], on_lose: [{ do: 'add_var', name: 'tears' }] },
	entities: [
		{ id: 'Ground', primitive: { shape: 'box', size: [20, 1, 100] }, ...at(0, -0.5, 30), components: { body: {} } },
		{ id: 'Hero', tags: ['player'], primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, ...at(0, 0.95, 0), components: { character: {}, health: { max: 2 }, script: { files: [{ src: 'diary.js' }] } } },
		{ id: 'Start', ...at(0, 0.95, 1), components: { spawn: {} } },
		{ id: 'Coin', ...at(0, 1, 4), components: { collectible: { respawn: 60, on_collect: [{ do: 'set_active', target: 'Crate', active: true }] } } },
		{ id: 'Crate', active: false, primitive: { shape: 'box' }, ...at(6, 0.5, 4), components: { body: { type: 'dynamic' } } },
		{ id: 'Gate', ...at(0, 1, 8), components: { checkpoint: { index: 0, size: GATE } } },
		{ id: 'Lift', primitive: { shape: 'box', size: [2, 0.2, 2] }, ...at(6, 0.2, 12), components: { body: {}, mover: { to: [0, 5, 0], speed: 1 } } },
		{ id: 'Lava', parent: 'Lift', ...at(-6, 1, 3), components: { hazard: { size: [4, 14, 1], damage: 2 } } },
		{ id: 'End', ...at(0, 1, 22), components: { goal: { size: GATE }, trigger: { size: GATE, on_exit: [{ do: 'add_score', value: 100 }] } } },
	],
};

/** The shell's part in it (core/boot.js), without a page: a restart makes the game again from its manifest. */
async function shell(raw = MANIFEST) {
	const { manifest, errors, warnings } = normalizeManifest(raw);
	assert.deepEqual([errors, warnings], [[], []]);
	const kept = new Map();
	const page = {
		game: null,
		old: null,
		kept,
		restarts: 0,
		async run() {
			const platform = { importScript: async () => ({ default: Diary }), storage: { get: (name, fallback) => kept.get(name) ?? fallback, set: (name, value) => kept.set(name, value) } };
			const game = new Game(structuredClone(manifest), { headless: true, scene: new THREE.Scene(), platform });
			game.log = [];
			for (const name of ['state', 'collected', 'checkpoint', 'respawn', 'lap', 'restart', 'trigger_enter', 'trigger_exit']) game.on(name, (event) => game.log.push(event.state || (event.entity ? `${name} ${event.entity.id}` : name)));
			game.on('restart', () => (page.restarts += 1));
			await game.init();
			page.game = game;
		},
		async again() {
			page.old = page.game;
			page.old.log.length = 0;
			page.old.dispose();
			await page.run();
		},
	};
	await page.run();
	return page;
}

const seconds = (game, count) => game.step(Math.round(count * 120));
const count = (game, line) => game.log.filter((entry) => entry === line).length;
const listeners = ({ events }) => Object.fromEntries([...events._map].map(([name, list]) => [name, list.length]).filter(([, size]) => size));
/** All that may be different between two games of one manifest, and must not be. */
const fresh = (game) => ({
	state: game.state,
	time: { ...game.time },
	vars: game.vars.all(),
	entities: game.snapshot([...game.entities.keys()]).entities,
	bodies: game.physics.world.bodies.len(),
	colliders: game.physics.world.colliders.len(),
	listeners: listeners(game),
	timers: game.systems.get('gameplay')._timers.length,
	throttle: ['move_y', 'jump'].map((name) => game.input.axis(name)),
	held: game.input.held,
	rules: game.rules.snapshot(),
	errors: game.errors,
});

/** From the countdown to the goal: a coin, a death in the lava, and through. Returns once the game is over. */
function playToTheEnd(game) {
	const hero = game.player;
	game.input.setVirtual('move_y', 1);
	seconds(game, 0.9);
	assert.ok(Math.abs(hero.position.z - 1) < 0.01, 'the countdown holds it at its spawn');
	assert.equal(game.vars.get('time'), 0);

	// Pausing in the middle of the countdown, and again later, stops everything that counts.
	const still = () => JSON.stringify([game.rules.snapshot(), game.vars.all(), game.time.elapsed, game.find('Lift').position.y, game.systems.get('gameplay')._timers.map(({ left }) => left), hero.position.z]);
	const pause = () => {
		game.pause();
		const before = still();
		for (let i = 0; i < 120; i++) game.frame(1 / 60);
		assert.equal(game.step(600), 0);
		assert.equal(still(), before, 'nothing goes on while the game is paused');
		game.resume();
	};
	pause();
	for (let i = 0; i < 120 * 10 && !count(game, 'collected Coin'); i++) game.step(1);
	assert.deepEqual([game.vars.get('score'), game.find('Crate').active], [1, true]);
	assert.equal(game.systems.get('gameplay')._timers.length, 1, 'the coin will be back');
	pause();

	for (let i = 0; i < 120 * 20 && !count(game, 'respawn Hero'); i++) game.step(1);
	const velocity = game.physics.velocityOf(hero);
	assert.ok(Math.hypot(velocity.x, velocity.y, velocity.z) < 1e-6, `back at rest, not at ${velocity.z} m/s`);
	assert.ok(Math.abs(hero.position.z - 8) < 1.2, `at the gate, not at ${hero.position.z}`);
	assert.deepEqual([game.vars.get('lives'), game.vars.get('health'), hero.get('health').value], [1, 2, 2], 'one death, one life, and the bar is full');
	game.runActions([{ do: 'set_active', target: 'Lift', active: false }]);
	assert.equal(game.find('Lava').active, false, 'the lava hangs on the lift');

	for (let i = 0; i < 120 * 20 && game.state === 'playing'; i++) game.step(1);
	assert.equal(game.state, 'won');
	assert.equal(count(game, 'respawn Hero'), 1);
}

test('title, countdown, coin, death, pause, win, and "Play again" starts from nothing, twice', LIMIT, async () => {
	const page = await shell();
	const first = fresh(page.game);
	assert.equal(page.game.state, 'ready', 'the title screen is up');
	page.game.frame(1 / 60);
	assert.equal(page.game.time.steps, 0, 'and nothing moves behind it');

	for (let round = 0; round < 3; round++) {
		const { game } = page;
		game.start();
		game.start();
		assert.equal(count(game, 'playing'), 1, 'pressing it twice starts it once');
		playToTheEnd(game);

		// Over is over, once.
		const at = game.time.steps;
		game.lose();
		game.win();
		game.start();
		game.resume();
		game.pause();
		seconds(game, 60);
		assert.deepEqual([game.state, game.time.steps], ['won', at]);
		assert.deepEqual([game.vars.get('cheers'), game.vars.has('tears')], [1, false]);
		assert.equal(count(game, 'won') + count(game, 'lost'), 1);

		const diary = game.player.get('script').get('diary.js');
		const heard = diary.heard.length;
		assert.deepEqual(diary.heard.filter((name) => name === 'won' || name === 'respawn'), ['respawn', 'won']);
		assert.deepEqual(game.errors, []);
		const score = game.vars.get('score');
		game.restart();
		assert.equal(page.restarts, round + 1);

		// The hero stands in the goal, whose trigger scores for leaving it.
		await page.again();
		assert.equal(page.old.vars.get('score'), score, 'putting the old game away scores nothing');
		assert.deepEqual([page.old.log, diary.heard.length], [[], heard], 'and nobody hears of it');
		assert.deepEqual([page.old.entities.size, page.old.physics, page.old.errors], [0, null, []]);
		assert.deepEqual(listeners(page.old), {});
		assert.deepEqual(fresh(page.game), first, 'the next game is the first one over again');
	}
	page.game.dispose();
});

test('time runs out once, and the end stops the clock', LIMIT, async () => {
	const page = await shell({ ...MANIFEST, rules: { ...MANIFEST.rules, time_limit: 3, on_lose: [{ do: 'add_var', name: 'tears' }, { do: 'win' }] } });
	const { game } = page;
	game.start();
	seconds(game, 10);
	assert.equal(game.state, 'lost');
	assert.deepEqual([game.vars.get('tears'), game.vars.get('time'), count(game, 'lost'), count(game, 'won')], [1, 3, 1, 0]);
	game.dispose();
});
