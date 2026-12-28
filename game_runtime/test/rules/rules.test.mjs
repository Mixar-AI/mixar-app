// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { normalizeManifest } from '../../src/index.js';
import { Course } from '../../src/rules/race.js';
import { PLAYER, enter, events, makeGame, near, seconds, visit } from '../gameplay/fixtures.mjs';

const at = (x, y, z, rotation) => ({ transform: { position: [x, y, z], ...(rotation ? { rotation } : {}) } });
const gate = (index, x = 0) => ({ id: `Gate${index}`, ...at(x, 1, index * 10), components: { checkpoint: { index } } });
const coin = (id, props = {}) => ({ id, components: { collectible: props } });
const CAR = { ...PLAYER, components: { vehicle: {} } };
const quarterLeft = [0, Math.SQRT1_2, 0, Math.SQRT1_2]; // facing +X

test('collect: the last collectible wins; a prefab does not count', async () => {
	const game = await makeGame({
		rules: { mode: 'collect', on_win: [{ do: 'set_var', name: 'cheer', value: 1 }] },
		entities: [PLAYER, coin('A'), coin('B'), coin('C', { value: 3 }), { ...coin('Prefab'), active: false }],
	});
	assert.equal(game.rules.collectiblesLeft, 3);
	visit(game, 'A');
	visit(game, 'B');
	assert.equal(game.state, 'playing');
	visit(game, 'C');
	assert.equal(game.state, 'won');
	assert.equal(game.vars.get('score'), 5);
	assert.equal(game.vars.get('cheer'), 1);
	assert.equal(events(game, 'state').at(-1).reason, 'collected');
});

test('collect with a target score wins at the score, not at the last coin', async () => {
	const game = await makeGame({ rules: { mode: 'collect', target_score: 2 }, entities: [PLAYER, coin('A', { respawn: 1 }), coin('B')] });
	visit(game, 'A');
	seconds(game, 1.5);
	assert.equal(game.state, 'playing');
	visit(game, 'A');
	assert.equal(game.state, 'won');
});

test('a two-lap race: in order only, lap times from "go", best lap, win', async () => {
	const game = await makeGame({ rules: { mode: 'race', laps: 2, countdown: 0 }, entities: [CAR, gate(0), gate(1), gate(2)] });
	const { vars } = game;
	assert.equal(vars.get('lap'), 1);
	assert.equal(game.rules.waypoint.id, 'Gate1');
	visit(game, 'Gate0'); // off the grid and over the line: not a lap
	assert.equal(events(game, 'lap').length, 0);
	seconds(game, 2);
	visit(game, 'Gate2'); // cutting the corner
	assert.equal(game.rules.snapshot().next_checkpoint, 1);
	assert.equal(events(game, 'message')[0].text, 'Missed a checkpoint');
	visit(game, 'Gate1');
	visit(game, 'Gate1'); // again: no message
	assert.equal(events(game, 'message').length, 1);
	assert.equal(vars.get('checkpoint'), 1);
	visit(game, 'Gate0'); // back over the line without Gate2
	assert.equal(vars.get('lap'), 1);
	visit(game, 'Gate2');
	seconds(game, 8);
	visit(game, 'Gate0');
	const first = events(game, 'lap')[0];
	assert.equal(first.lap, 1);
	assert.ok(near(first.time, 10, 0.1), String(first.time));
	assert.equal(vars.get('lap'), 2);
	assert.equal(game.state, 'playing');

	visit(game, 'Gate1');
	seconds(game, 6);
	visit(game, 'Gate2');
	visit(game, 'Gate0');
	const second = events(game, 'lap')[1];
	assert.ok(near(second.time, 6, 0.1), String(second.time));
	assert.equal(second.best, second.time);
	assert.ok(near(vars.get('best_lap'), second.time, 1e-3));
	assert.equal(vars.get('lap'), 2);
	assert.equal(game.state, 'won');
	assert.deepEqual(events(game, 'checkpoint').map((event) => [event.index, event.lap]), [[0, 1], [1, 1], [2, 1], [0, 1], [1, 2], [2, 2], [0, 2]]);
	assert.deepEqual(game.errors, []);
});

test('a course copes with gaps in the numbers and with a single line', () => {
	const gaps = new Course([30, 10, 20, 20], 1);
	assert.deepEqual([gaps.pass(20, 1), gaps.pass(10, 2), gaps.pass(30, 3), gaps.complete, gaps.pass(10, 9)], ['checkpoint', 'wrong', 'checkpoint', true, 'finish']);
	assert.equal(gaps.best, 9);
	const line = new Course([0], 2);
	assert.deepEqual([line.pass(0, 0.5), line.pass(0, 1), line.pass(0, 20), line.pass(0, 21), line.pass(0, 35)], ['start', 'again', 'lap', 'again', 'finish']);
	assert.deepEqual(line.lapTimes, [20, 15]);
});

test('the countdown holds the player, even a virtual throttle, and the clock waits for "go"', async () => {
	const game = await makeGame({ rules: { mode: 'race', countdown: 3 }, entities: [CAR, gate(0), gate(1), gate(2)] });
	const car = game.player.get('vehicle');
	game.input.setVirtual('throttle', 1);
	seconds(game, 2.9);
	assert.deepEqual([car.throttle, car.handbrake, game.rules.clock], [0, 1, 0]);
	assert.ok(game.rules.countdown > 0);
	assert.equal(game.input.held, true);
	seconds(game, 0.2);
	assert.deepEqual([car.throttle, car.handbrake, game.rules.countdown], [1, 0, null]);
	assert.ok(game.rules.clock > 0 && game.rules.clock < 0.2);
	assert.deepEqual(game.systems.get('audio').played, ['countdown', 'countdown', 'countdown', 'go']);
});

test('point to point: a goal counts once every checkpoint is behind', async () => {
	const game = await makeGame({ rules: { mode: 'time_trial', countdown: 0 }, entities: [CAR, gate(0), gate(1), { id: 'End', components: { goal: {} } }] });
	visit(game, 'End');
	assert.equal(game.state, 'playing');
	visit(game, 'Gate1');
	assert.equal(game.rules.waypoint.id, 'End');
	visit(game, 'End');
	assert.equal(game.state, 'won');
});

test('point to point: going back over a checkpoint never finishes the race', async () => {
	const end = { id: 'End', components: { goal: {} } };
	for (const mode of ['race', 'time_trial']) {
		for (const gates of [[gate(0)], [gate(0), gate(1)], [gate(0), gate(1), gate(2)]]) {
			const game = await makeGame({ rules: { mode, countdown: 0 }, entities: [CAR, ...gates, end] });
			for (let i = 0; i < gates.length; i++) visit(game, `Gate${i}`);
			seconds(game, 5);
			for (let i = gates.length - 1; i >= 0; i--) visit(game, `Gate${i}`);
			assert.deepEqual([game.state, events(game, 'lap').length, game.rules.waypoint.id], ['playing', 0, 'End'], `${mode}, ${gates.length} checkpoints`);
			visit(game, 'End');
			assert.equal(game.state, 'won');
			assert.deepEqual(game.errors, []);
		}
	}
});

test('a time trial remembers the best lap in this browser', async () => {
	const kept = new Map();
	const storage = { get: (name, fallback) => kept.get(name) ?? fallback, set: (name, value) => kept.set(name, value) };
	const play = async (lap) => {
		const game = await makeGame({ rules: { mode: 'time_trial', laps: 1, countdown: 0 }, entities: [CAR, gate(0), gate(1)] }, { storage });
		seconds(game, lap);
		visit(game, 'Gate1');
		visit(game, 'Gate0');
		assert.equal(game.state, 'won');
		return game.rules.record;
	};
	assert.ok(near(await play(5), 5, 0.1));
	assert.ok(near(await play(9), 5, 0.1));
	assert.ok(near(await play(4), 4, 0.1));
});

test('running out of time loses, and in survive it wins', async () => {
	const lost = await makeGame({ rules: { mode: 'reach_goal', time_limit: 2, on_lose: [{ do: 'add_var', name: 'sad' }] }, entities: [PLAYER, { id: 'End', components: { goal: {} } }] });
	seconds(lost, 1.9);
	assert.equal(lost.state, 'playing');
	assert.equal(lost.vars.get('time'), 1.9);
	assert.ok(near(lost.rules.timeLeft, 0.1, 1e-6));
	seconds(lost, 0.2);
	assert.equal(lost.state, 'lost');
	assert.equal(lost.vars.get('sad'), 1);
	assert.equal(events(lost, 'state').at(-1).message, 'Out of time');
	const won = await makeGame({ rules: { mode: 'survive', time_limit: 1 }, entities: [PLAYER] });
	assert.equal(won.step(500), 120);
	assert.equal(won.state, 'won');
});

test('`time` changes ten times a second, not at every step', async () => {
	const game = await makeGame({ entities: [PLAYER] });
	let changes = 0;
	game.on('var_changed', () => (changes += 1));
	seconds(game, 2);
	assert.equal(changes, 20);
});

test('a fall puts the player back at the start and costs one life, however late the position is written', async () => {
	const game = await makeGame({ rules: { lives: 2, fall_y: -5 }, entities: [{ ...PLAYER, ...at(1, 0, 1) }] });
	assert.equal(game.vars.get('lives'), 2);
	const { rules } = game;
	const respawn = rules.respawn.bind(rules);
	// Physics that writes the new position only some steps later.
	rules.respawn = (entity) => {
		respawn(entity);
		entity.position.y = -6;
	};
	game.player.position.y = -6;
	game.step(5);
	assert.equal(game.vars.get('lives'), 1);
	assert.equal(events(game, 'respawn').length, 1);
	game.player.position.set(1, 0, 1);
	game.step(1);
	game.player.position.y = -6;
	game.step(1);
	assert.equal(game.vars.get('lives'), 0);
	assert.equal(game.state, 'lost');
	assert.equal(events(game, 'state').at(-1).reason, 'lives');
});

test('without lives a fall costs nothing, and a level built low is not a fall', async () => {
	const game = await makeGame({ entities: [{ ...PLAYER, ...at(0, -100, 0) }] });
	game.step(3);
	assert.equal(events(game, 'respawn').length, 0);
	game.player.position.y = -131;
	game.step(3);
	assert.equal(game.player.position.y, -100);
	assert.equal(game.state, 'playing');
});

test('health at zero costs a life and is filled again', async () => {
	const game = await makeGame({ rules: { lives: 2 }, entities: [{ ...PLAYER, components: { health: { max: 1 } } }] });
	game.player.get('health').damage(1);
	assert.deepEqual([game.vars.get('lives'), game.vars.get('health'), game.state], [1, 1, 'playing']);
	game.player.get('health').damage(1);
	assert.equal(game.state, 'lost');
});

test('a vehicle starts at the spawn and comes back at the last checkpoint, facing the way it was going', async () => {
	const game = await makeGame({
		entities: [{ ...CAR, ...at(50, 0, 0) }, { id: 'Grid', ...at(2, 1, 3, quarterLeft), components: { spawn: {} } }, gate(1)],
	});
	const car = game.player.get('vehicle');
	assert.deepEqual(car.resets[0].position, [2, 1, 3]);
	assert.ok(near(car.resets[0].yaw, Math.PI / 2));

	game.input.setVirtual('reset', 1);
	game.step(3);
	assert.equal(car.resets.length, 2, 'one press is one reset');
	assert.equal(car.resetPresses, 0, 'the vehicle never hears the press the rules dealt with');
	assert.deepEqual(car.resets[1].position, [2, 1, 3]);
	game.input.setVirtual('reset', null);
	game.step(1);

	game.player.position.set(-4, 0.5, 11);
	game.physics.velocity = { x: 0, y: 0, z: -20 };
	enter(game, 'Gate1');
	assert.equal(game.rules.lastCheckpoint.id, 'Gate1');
	game.player.position.set(0, -31, 0);
	game.step(1);
	assert.deepEqual(car.resets[2].position, [-4, 0.5, 11]);
	assert.ok(near(Math.abs(car.resets[2].yaw), Math.PI));
	assert.equal(events(game, 'respawn').at(-1).entity.id, 'Player');
});

test('anything else goes through physics, and a spawn can be for another entity', async () => {
	const game = await makeGame({
		entities: [PLAYER, { id: 'Rival', components: { body: { type: 'dynamic' } } }, { id: 'S', ...at(0, 2, 9), components: { spawn: { for: 'Rival' } } }],
	});
	assert.deepEqual(game.physics.teleports.map(({ id, position }) => ({ id, position })), [{ id: 'Rival', position: [0, 2, 9] }]);
	game.find('Rival').position.set(7, 7, 7);
	game.rules.respawn(game.find('Rival'));
	assert.deepEqual(game.find('Rival').position.toArray(), [0, 2, 9]);
	assert.deepEqual(game.player.position.toArray(), [0, 0, 0]);
});

test('no physics at all: the rules still run', async () => {
	const game = await makeGame({ entities: [{ ...PLAYER, ...at(0, 3, 0) }, gate(0)] }, { physics: false });
	game.player.position.y = -40;
	game.step(2);
	assert.equal(game.player.position.y, 3);
	assert.deepEqual(game.errors, []);
});

test('a mode the scene cannot serve is an error the agent can read', async () => {
	const race = await makeGame({ rules: { mode: 'race' }, entities: [PLAYER] });
	assert.match(race.errors[0].message, /race needs `checkpoint` entities/);
	const survive = await makeGame({ rules: { mode: 'survive' }, entities: [PLAYER] });
	assert.match(survive.errors[0].message, /needs a `time_limit`/);
});

test('a time trial with `laps` 0 goes on until the time is up: won with a lap done, lost without', async () => {
	const entities = [CAR, gate(0), gate(1), gate(2)];
	const lap = (game) => {
		for (const id of ['Gate1', 'Gate2', 'Gate0']) {
			seconds(game, 2);
			visit(game, id);
		}
	};
	const { manifest, warnings } = normalizeManifest({ format: 'mixar.game/1', title: 'Endless', rules: { mode: 'time_trial', laps: 0, countdown: 0, time_limit: 60 }, entities: [] });
	assert.deepEqual([manifest.rules.laps, warnings], [0, []]);
	const game = await makeGame({ rules: manifest.rules, entities });
	for (let i = 0; i < 7; i++) lap(game);
	assert.deepEqual([game.state, game.vars.get('lap'), events(game, 'lap').length], ['playing', 8, 7]);
	seconds(game, 60);
	assert.deepEqual([game.state, events(game, 'state').at(-1).reason], ['won', 'time']);

	const idle = await makeGame({ rules: manifest.rules, entities });
	seconds(idle, 61);
	assert.equal(idle.state, 'lost');

	const free = await makeGame({ rules: { ...manifest.rules, time_limit: 0 }, entities });
	for (let i = 0; i < 12; i++) lap(free);
	assert.equal(free.state, 'playing', 'with no limit of either kind it never ends');
});

test('only a finished run from A to B is a time to beat', async () => {
	const kept = new Map();
	const storage = { get: (name, fallback) => kept.get(name) ?? fallback, set: (name, value) => kept.set(name, value) };
	const circuit = await makeGame({ rules: { mode: 'time_trial', target_score: 1, countdown: 0 }, entities: [CAR, gate(0), gate(1)] }, { storage });
	seconds(circuit, 1);
	circuit.vars.add('score', 1);
	assert.deepEqual([circuit.state, kept.size], ['won', 0], 'won on points, without a lap');
	const end = { id: 'End', components: { goal: {} } };
	const early = await makeGame({ rules: { mode: 'time_trial', target_score: 1, countdown: 0 }, entities: [CAR, end] }, { storage });
	seconds(early, 1);
	early.vars.add('score', 1);
	assert.deepEqual([early.state, kept.size], ['won', 0], 'won on points, short of a goal that was open all along');
	const run = await makeGame({ rules: { mode: 'time_trial', countdown: 0 }, entities: [CAR, gate(0), gate(1), end] }, { storage });
	visit(run, 'Gate1');
	seconds(run, 4);
	visit(run, 'End');
	assert.ok(near(kept.get('best_lap'), 4, 0.1));
});

test('collect: the last one left destroyed with its gate wins; hidden with it, it is still to be found', async () => {
	const entities = [PLAYER, coin('A'), { id: 'Gate' }, { ...coin('B'), parent: 'Gate' }];
	const destroy = [{ do: 'destroy', target: 'Gate' }];
	const game = await makeGame({ rules: { mode: 'collect' }, entities });
	visit(game, 'A');
	game.runActions(destroy);
	assert.equal(game.state, 'playing', 'the rest of the list is still to come');
	game.step(1);
	assert.equal(game.state, 'won');
	const none = await makeGame({ rules: { mode: 'collect' }, entities: entities.filter(({ id }) => id !== 'A') });
	none.runActions(destroy);
	seconds(none, 1);
	assert.equal(none.state, 'playing', 'nobody has found anything');

	const hidden = await makeGame({ rules: { mode: 'collect' }, entities });
	visit(hidden, 'A');
	hidden.find('Gate').setActive(false);
	seconds(hidden, 2);
	assert.equal(hidden.state, 'playing', 'it may be back');
	hidden.find('Gate').setActive(true);
	visit(hidden, 'B');
	assert.equal(hidden.state, 'won');
});

test('a game that is over is not started again, and ends once', async () => {
	const game = await makeGame({ rules: { target_score: 1, on_win: [{ do: 'add_score' }, { do: 'win' }, { do: 'lose' }] }, entities: [PLAYER] });
	game.vars.add('score', 1);
	game.start();
	game.lose();
	game.step(10);
	assert.deepEqual([game.state, game.vars.get('score'), events(game, 'state').length], ['won', 2, 3]); // ready, playing, won
});
