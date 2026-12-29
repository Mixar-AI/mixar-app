// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { Component } from '../../src/core/component.js';
import { COMMANDS, input, run, screenshot, start, status, wait } from '../../src/dev/commands.js';
import { holdOf } from '../../src/dev/hold.js';
import { FakeInput, makeGame } from './helpers.mjs';

const near = (value, wanted, by = 0.2) => assert.ok(Math.abs(value - wanted) < by, `${value} is not near ${wanted}`);

/** Make every frame cost real time, so that a run has to give way to the page. */
function slowDown(game) {
	const car = game.find('Car').get('vehicle');
	const update = car.update.bind(car);
	car.update = () => {
		update();
		for (const until = performance.now() + 0.05; performance.now() < until;);
	};
}

test('the command list is the contract, and nothing evaluates code', () => {
	assert.deepEqual(Object.keys(COMMANDS).sort(), ['input', 'run', 'screenshot', 'start', 'status', 'wait']);
});

test('status names the engine, the renderer and the player, and leaves the scenery out', async () => {
	const game = await makeGame();
	const report = status(game);
	assert.equal(report.backend, 'webgl2');
	assert.equal(report.player, 'Car');
	assert.match(report.engine, /^\d+\.\d+\.\d+$/);
	assert.deepEqual(report.snapshot.entities.map((entity) => entity.id), ['Car']);
	assert.equal(report.snapshot.entities_omitted, 2);
});

test('run moves an object that is only written once per frame', async () => {
	const game = await makeGame();
	await start(game, { hold: true });
	const result = await run(game, { steps: [{ set: { throttle: 1 }, seconds: 3 }], sample_every: 0.5 });
	assert.equal(result.stopped, 'completed');
	near(result.seconds, 3, 0.02);
	near(game.find('Car').position.z, 30);
	near(result.samples.at(-1).entities.Car.position[2], 30);
	assert.equal(result.samples.length, 7);
	assert.equal(result.samples[2].entities.Car.speed_kmh, 36);
	assert.equal(result.top_speed_kmh, 36);
	assert.deepEqual(result.moved.map((item) => item.id), ['Car']);
	assert.equal(result.final.player, 'Car');
	assert.equal(result.final.state, 'playing');
	assert.ok(JSON.stringify(result));
	// Everything is let go, and the page's own loop has the game again.
	assert.equal(game.input.values.size, 0);
	assert.equal(Object.hasOwn(game, 'frame'), false);
	assert.equal(game.render.enabled, true);
	assert.equal(game.render.drawn, 0);
});

test('an input stays pressed until a later step changes it', async () => {
	const game = await makeGame();
	await start(game);
	const steps = [{ set: { throttle: 1 }, seconds: 1 }, { set: { steer: 1 }, seconds: 1 }, { set: { throttle: null }, seconds: 1 }];
	await run(game, { steps });
	near(game.find('Car').position.z, 20);
});

test('while a run is held the page loop cannot move the game, and the next run carries on', async () => {
	const game = await makeGame();
	await start(game, { hold: true });
	game.frame(0.25);
	assert.equal(game.time.steps, 0);
	const first = await run(game, { steps: [{ set: { throttle: 1 }, seconds: 1 }], hold: true });
	assert.equal(game.input.values.get('throttle'), 1);
	const steps = game.time.steps;
	game.frame(0.25);
	game.frame(0.25);
	assert.equal(game.time.steps, steps);
	const second = await run(game, { steps: [{ set: { throttle: 1 }, seconds: 1 }], hold: true });
	assert.equal(second.samples[0].t, first.samples.at(-1).t);
	near(second.moved[0].distance, 20); // since the playtest began, not since the last command
	await run(game, { steps: [] }); // how the bridge gives the game back
	assert.equal(holdOf(game).held, false);
	assert.equal(game.input.values.size, 0);
	game.frame(0.05);
	assert.ok(game.time.steps > steps);
});

test('the page loop cannot add steps while a long run yields', async () => {
	const game = await makeGame();
	await start(game);
	const timer = setInterval(() => game.frame(0.25), 0);
	const slow = { steps: [{ set: { throttle: 1 }, seconds: 60 }] };
	slowDown(game);
	const result = await run(game, slow);
	clearInterval(timer);
	assert.ok(result.wall_ms > 50, 'long enough to have yielded');
	near(result.seconds, 60, 0.02);
	near(result.samples.at(-1).entities.Car.position[2], 600, 0.5);
	assert.ok(result.samples.length <= 60);
});

test('a race countdown is sat out before the first step', async () => {
	class Countdown extends FakeInput {
		held = true;
		fixedUpdate() {
			this.held = this.game.time.elapsed < 3;
		}
	}
	const game = await makeGame({ systems: [Countdown] });
	await start(game, { hold: true });
	const result = await run(game, { steps: [{ set: { throttle: 1 }, seconds: 2 }] });
	near(result.countdown, 3, 0.05);
	near(game.find('Car').position.z, 20, 0.3);
});

test('a game that ends stops the run and says how', async () => {
	class Finish extends Component {
		static type = 'finish_test';
		update() {
			if (this.game.find('Car').position.z > 5) this.game.win({ message: 'Done' });
		}
	}
	const entities = [{ id: 'Car', components: { vehicle: {} } }, { id: 'Line', components: { finish_test: {} } }];
	const game = await makeGame({ entities, components: [Finish] });
	await start(game);
	const result = await run(game, { steps: [{ set: { throttle: 1 }, seconds: 10 }, { set: { brake: 1 }, seconds: 10 }] });
	assert.equal(result.stopped, 'won');
	assert.ok(result.seconds < 1);
	assert.deepEqual(result.events.map(({ event, state, message }) => [event, state, message]), [['state', 'won', 'Done']]);
	assert.equal(result.samples.at(-1).state, 'won');
});

test('events name entities, collisions keep the hardest, and errors are seen', async () => {
	class Noisy extends Component {
		static type = 'noisy_test';
		count = 0;
		fixedUpdate() {
			const { game, entity } = this;
			this.count += 1;
			game.emit('collision', { entity, other: game.find('Ground'), impulse: this.count });
			game.emit('collision', { entity, other: null, impulse: 0.2 });
			if (this.count === 5) entity.emit('collected', { by: game.player });
			if (this.count === 9) throw new Error('the script broke');
		}
	}
	const game = await makeGame({ entities: [{ id: 'Ground' }, { id: 'Car', components: { vehicle: {}, noisy_test: {} } }], components: [Noisy] });
	await start(game);
	const result = await run(game, { steps: [{ seconds: 0.5 }], collision_min: 2 });
	const collisions = result.events.filter((event) => event.event === 'collision');
	assert.deepEqual(collisions.map((event) => event.impulse), [2, 3, 4, 5, 6, 7, 8, 9]);
	assert.deepEqual([collisions[0].entity, collisions[0].other], ['Car', 'Ground']);
	const collected = result.events.find((event) => event.event === 'collected');
	assert.deepEqual([collected.entity, collected.by], ['Car', 'Car']);
	const error = result.events.find((event) => event.event === 'error');
	assert.equal(error.message, 'the script broke');
	assert.equal(error.where, 'Car.noisy_test.fixedUpdate');
	assert.equal(game.errors.length, 1);
	assert.ok(JSON.stringify(result));
});

test('the player going into and out of things is told, a little of it, and never instead of how it ended', async () => {
	class Doors extends Component {
		static type = 'doors_test';
		count = 0;
		fixedUpdate() {
			const { game } = this;
			const [car, pad, crate, coin, hook] = ['Car', 'Pad', 'Crate', 'Coin', 'Hook'].map((id) => game.find(id));
			this.count += 1;
			if (this.count === 1) {
				pad.emit('trigger_enter', { other: crate, trigger: pad });
				hook.emit('trigger_enter', { other: car, trigger: hook });
				coin.emit('trigger_enter', { other: car, trigger: coin });
				coin.emit('collected', { by: car });
				crate.emit('trigger_enter', { other: car, trigger: crate });
			}
			pad.emit(this.count % 2 ? 'trigger_enter' : 'trigger_exit', { other: car, trigger: pad });
			if (this.count === 100) game.win();
		}
	}
	class Coin extends Component {
		static type = 'collectible';
		taken = true;
	}
	const entities = [{ id: 'Pad' }, { id: 'Crate' }, { id: 'Coin', components: { collectible: {} } }, { id: 'Car', components: { vehicle: {}, doors_test: {} } }, { id: 'Hook', parent: 'Car' }];
	const game = await makeGame({ entities, components: [Doors, Coin] });
	await start(game);
	const result = await run(game, { steps: [{ seconds: 2 }] });
	const told = result.events.filter(({ event }) => event.startsWith('trigger_'));
	assert.deepEqual(told.slice(0, 3), [
		{ t: 0, event: 'trigger_enter', entity: 'Crate', other: 'Car' },
		{ t: 0, event: 'trigger_enter', entity: 'Pad', other: 'Car' },
		{ t: 0.008, event: 'trigger_exit', entity: 'Pad', other: 'Car' },
	], 'not the crate on the pad, not what the car carries, and a coin only as collected');
	assert.equal(told.length, 24);
	assert.equal(result.events_dropped, 101 - 24);
	assert.deepEqual(result.events.filter(({ event }) => !event.startsWith('trigger_')).map(({ event, state }) => state || event), ['collected', 'won']);
});

test('places are in the world: what rides on the car moves with it', async () => {
	const game = await makeGame({ entities: [{ id: 'Car', transform: { position: [5, 0, 0] }, components: { vehicle: {} } }, { id: 'Trailer', parent: 'Car', transform: { position: [0, 1, -3] }, components: { body: {} } }, { id: 'Tree', components: { body: {} } }] });
	await start(game);
	const result = await run(game, { steps: [{ set: { throttle: 1 }, seconds: 1 }], ids: ['Trailer'] });
	assert.deepEqual(result.moved.map(({ id }) => id), ['Car', 'Trailer']);
	assert.equal(result.moved[0].distance, result.moved[1].distance);
	const { Car, Trailer } = result.samples.at(-1).entities;
	assert.ok(Car.position[2] > 9);
	assert.ok(Math.abs(Car.position[2] - 3 - Trailer.position[2]) < 0.002 && Trailer.position[1] === 1);
	assert.deepEqual(result.final.entities.map(({ id }) => id), ['Car', 'Trailer'], 'scenery that moved is worth telling');
});

test('a position that is no longer a number is reported as null, not hidden', async () => {
	class Lost extends Component {
		static type = 'lost_test';
		update() {
			this.entity.position.x = NaN;
		}
	}
	const game = await makeGame({ entities: [{ id: 'Car', components: { vehicle: {}, lost_test: {} } }], components: [Lost] });
	await start(game);
	const result = await run(game, { steps: [{ seconds: 0.2 }] });
	assert.equal(result.samples.at(-1).entities.Car.position[0], null);
	assert.deepEqual(result.moved, [{ id: 'Car', distance: null }]);
});

test('bad steps are refused before anything runs', async () => {
	const game = await makeGame();
	await start(game);
	await assert.rejects(run(game, { steps: 'go' }), /must be a list/);
	await assert.rejects(run(game, { steps: [{ set: {} }] }), /seconds/);
	await assert.rejects(run(game, { steps: [{ seconds: 500 }] }), /at most 120 s/);
	await assert.rejects(run(game, { steps: [{ set: { throttle: 'full' }, seconds: 1 }] }), /needs a number/);
	assert.equal(holdOf(game).held, false);
});

test('a slow machine reports what it managed', async () => {
	const game = await makeGame();
	await start(game);
	slowDown(game);
	const result = await run(game, { steps: [{ seconds: 120 }] }, { maxWallMs: 1 });
	assert.equal(result.stopped, 'too_slow');
	assert.ok(result.seconds > 0 && result.seconds < 120);
});

test('a run whose game went away fails', async () => {
	const game = await makeGame();
	await start(game);
	slowDown(game);
	await assert.rejects(run(game, { steps: [{ seconds: 120 }] }, { gone: () => true }), /restarted/);
});

test('input and wait use the page loop', async () => {
	const game = await makeGame();
	await start(game, { hold: true });
	assert.deepEqual(input(game, { set: { throttle: true } }), { inputs: ['throttle'], state: 'playing' });
	const timer = setInterval(() => game.frame(0.02), 5);
	const report = await wait(game, { seconds: 0.1 });
	clearInterval(timer);
	assert.ok(report.snapshot.time.steps > 0);
});

test('a screenshot is drawn first and shrinks until it fits', async () => {
	const game = await makeGame();
	const small = await screenshot(game, {});
	assert.deepEqual([small.mime, small.width, small.height], ['image/jpeg', 640, 360]);
	assert.equal(game.render.drawn, 1);
	game.render.size = 600 * 1024;
	const shrunk = await screenshot(game, { width: 640 });
	assert.ok(shrunk.base64.length <= 300 * 1024);
	assert.equal(shrunk.width, 480);
	game.render.size = 9e6;
	await assert.rejects(screenshot(game, {}), /too large/);
	const blind = await makeGame({ systems: [FakeInput] });
	await assert.rejects(screenshot(blind, {}), /no renderer/);
	await start(blind);
	const none = await makeGame({ systems: [] });
	await start(none);
	none.find('Car').remove('vehicle');
	await assert.rejects(run(none, { steps: [{ set: { throttle: 1 }, seconds: 1 }] }), /no input system/);
});
