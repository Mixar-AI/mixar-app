// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Registry } from '../../src/core/registry.js';
import { System } from '../../src/core/system.js';
import { isAim } from '../../src/dev/aim.js';
import { run, start } from '../../src/dev/commands.js';
import { holdOf } from '../../src/dev/hold.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { makeGame as fake } from './helpers.mjs';
import { makeGame as headless } from '../gameplay/fixtures.mjs';
import { makeGame, makeView } from '../input/view.mjs';

let view;
before(() => (view = makeView()));
after(() => view.restore());

const gameplay = new Registry();
installGameplay(gameplay);
const Mover = gameplay.components.get('mover');

/** A shot at whatever the player points at. */
class Gallery extends System {
	static id = 'gallery';
	fixedUpdate() {
		const { game } = this;
		if (!game.input.pressed('fire')) return;
		game.vars.add('shots', 1);
		const hit = game.camera.pick({ tag: 'target' });
		if (hit) game.vars.add('score', 10);
	}
}

const duck = (id, position, more = {}) => ({ id, tags: ['target'], primitive: { shape: 'box', size: [0.6, 0.6, 0.6] }, transform: { position }, ...more });
const RUNNER = duck('Runner', [-6, 1, 0], { components: { mover: { to: [12, 0, 0], speed: 6 } } });

async function make(entities) {
	const eye = new THREE.PerspectiveCamera(60);
	eye.position.set(0, 1, 10);
	const game = await makeGame(view, { player: null, input: { pointer: 'aim' }, camera: { mode: 'fixed', node: 'Eye' }, entities },
		{ start: false, systems: [Gallery], components: [Mover], platform: { nodes: new Map([['Eye', eye]]) } });
	await start(game, { hold: true });
	return game;
}

test('an aim at an entity follows it while it moves, and a shot at the end of the step hits', async () => {
	const game = await make([RUNNER]);
	const result = await run(game, { steps: [{ aim: 'Runner', seconds: 1.3 }, { set: { fire: 1 }, seconds: 0.2 }], hold: true });
	assert.deepEqual(game.errors, []);
	assert.ok(result.moved[0].id === 'Runner' && result.moved[0].distance > 8);
	assert.deepEqual([result.final.vars.shots, result.final.vars.score], [1, 10]);
	const [aim] = result.aims;
	assert.deepEqual([result.aims.length, aim.t, aim.aim, aim.visible, aim.under], [1, 0, 'Runner', true, 'Runner']);
	const { input, camera } = result.final.systems;
	assert.ok(input.pointer.x > aim.x + 0.3, `it went along: ${aim.x} -> ${input.pointer.x}`);
	assert.deepEqual([input.pointer.inside, camera.pick.entity], [true, 'Runner']);
	assert.ok(camera.pick.distance > 9 && JSON.stringify(result));
	// Held between two commands, and let go with the last.
	assert.equal(holdOf(game).aim, 'Runner');
	await run(game, { steps: [] });
	assert.deepEqual([holdOf(game).aim, game.input.pointer.inside], [null, false]);
	game.dispose();
});

test('an aim stays until another step aims elsewhere or lets go; a place in the view stands still', async () => {
	const game = await make([RUNNER]);
	const where = [];
	const step = async (one) => {
		const result = await run(game, { steps: [{ seconds: 0.2, ...one }], hold: true });
		where.push(game.input.pointer.x);
		return result;
	};
	await step({ aim: 'Runner' });
	await step({ set: { fire: 1 } });
	assert.ok(where[1] > where[0]);
	const placed = await step({ aim: [0.2, -0.1] });
	assert.deepEqual(placed.aims, [{ t: 0.4, aim: [0.2, -0.1], x: 0.2, y: -0.1, visible: true, under: null }]);
	await step({});
	assert.deepEqual(where.slice(2), [0.2, 0.2]);
	await step({ aim: null });
	assert.equal(game.input.pointer.inside, false, 'the player\'s again');
	game.dispose();
});

test('it says when the aim could not work: out of the picture, behind something, or nobody by that name', async () => {
	const game = await make([duck('Far', [60, 0, 0]), duck('Hidden', [0, 1, 0]), { id: 'Crate', primitive: { shape: 'box', size: [2, 2, 1] }, transform: { position: [0, 1, 3] } }]);
	const { aims } = await run(game, { steps: ['Far', 'Hidden', 'Nobody'].map((aim) => ({ aim, seconds: 0.1 })), hold: true });
	assert.deepEqual(aims.map(({ aim, visible, under, missing }) => [aim, visible, under, missing]), [
		['Far', false, null, undefined], ['Hidden', true, 'Crate', undefined], ['Nobody', undefined, undefined, true],
	]);
	assert.equal('pick' in game.camera.snapshot(), false, 'the check is not the game\'s own pick');
	game.dispose();
});

test('what is no aim is refused before anything runs, and a game with no view can still be pointed at', async () => {
	for (const good of [null, undefined, 'Duck', [0, 1]]) assert.equal(isAim(good), true);
	for (const bad of ['', 3, {}, [1], [0, 'a'], [0, NaN], [1, 2, 3]]) assert.equal(isAim(bad), false);
	const game = await headless({ entities: [duck('Duck', [0, 0, 0])] }, { start: false });
	await start(game, { hold: true });
	await assert.rejects(run(game, { steps: [{ aim: [1], seconds: 1 }] }), /"aim" is an entity's name/);
	assert.equal(game.time.steps, 0);
	await assert.rejects(run(game, { steps: [{ aim: 'Duck', seconds: 1 }] }), /draws no view/);
	const placed = await run(game, { steps: [{ aim: [0.5, 0.5], seconds: 0.1 }], hold: true });
	assert.deepEqual(placed.final.systems.input.pointer, { x: 0.5, y: 0.5, inside: true });
	const old = await fake();
	await start(old);
	await assert.rejects(run(old, { steps: [{ aim: 'Car', seconds: 1 }] }), /no input system/);
});
