// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Scripts that would make things for ever: the game says so once and goes on, with the real physics under it.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { MAX_ENTITIES } from '../../src/core/spawn_guard.js';
import { Behaviour, Game, normalizeManifest } from '../../src/index.js';

const LIMIT = { timeout: 20_000 };
const settled = () => new Promise((resolve) => setTimeout(resolve, 0));
const CRATE = { id: 'Crate', primitive: { shape: 'box' }, transform: { position: [0, 3, 0] }, components: { body: { type: 'dynamic' }, script: { files: [{ src: 'crate.js' }] } } };
const FLOOR = { id: 'Floor', primitive: { shape: 'box', size: [200, 1, 200] }, transform: { position: [0, -0.5, 0] }, components: { body: {} } };

/** A started game with these scripts: file name -> Behaviour. */
async function play(entities, scripts, prepare = () => {}) {
	const { manifest, errors } = normalizeManifest({ format: 'mixar.game/1', entities: [FLOOR, ...entities] });
	assert.deepEqual(errors, []);
	const game = new Game(manifest, { headless: true, scene: new THREE.Scene(), platform: { importScript: async (src) => ({ default: scripts[src] }) } });
	prepare(game);
	await game.init();
	game.start();
	await settled();
	return game;
}
const named = (game, start) => [...game.entities.keys()].filter((id) => id.startsWith(start));
const refusals = (game) => game.errors.filter(({ where }) => where === 'spawn').map(({ message }) => message);

/** The game still steps, and quickly: a pile of a thousand in one place would take minutes. */
function goesOn(game) {
	const from = performance.now();
	assert.equal(game.step(120), 120);
	assert.ok(performance.now() - from < 5000, `a second of play took ${performance.now() - from} ms`);
}

const CLONES = {
	'in init': class extends Behaviour { init() { this.game.spawn('Crate'); } },
	'three at a time': class extends Behaviour { init() { for (let i = 0; i < 3; i++) this.game.spawn('Crate'); } },
	'in start': class extends Behaviour { start() { this.game.spawn('Crate'); } },
	'after an await': class extends Behaviour {
		async init() {
			await null;
			await Promise.resolve();
			this.game.spawn('Crate');
		}
	},
	'by its own name': class extends Behaviour { init() { this.game.spawn(this.entity.id); } },
};
for (const [how, Clone] of Object.entries(CLONES)) {
	test(`a script that copies its own source ${how} is stopped at the first copy`, LIMIT, async () => {
		const made = how === 'three at a time' ? 3 : 1;
		// Set up with the game: the original makes its copies, and they make none.
		const game = await play([CRATE], { 'crate.js': Clone });
		assert.equal(named(game, 'Crate').length, 1 + made);
		assert.equal(refusals(game).length, 1, 'said once, however many asked');
		assert.match(refusals(game)[0], /^"Crate" was not copied: .*this\.entity\.id === 'Crate'/);
		goesOn(game);

		// And in the middle of play, where nothing waits for a script to be done.
		game.spawn('Crate', { id: 'Late', position: [9, 3, 0] });
		await settled();
		assert.equal(named(game, '').length, 1 + 1 + made + 1);
		goesOn(game);
		assert.equal(game.errors.length, 1);
		game.dispose();
	});
}

test('it is stopped whoever else is being set up at the time', LIMIT, async () => {
	const door = { id: 'Door', active: false, components: { script: { files: [{ src: 'door.js' }] } } };
	const game = await play([{ ...CRATE, active: false }, door], {
		'crate.js': class extends Behaviour { init() { if (this.entity.id !== 'Crate') for (let i = 0; i < 3; i++) this.game.spawn('Crate'); } },
		'door.js': class extends Behaviour { async init() { for (let i = 0; i < 50; i++) await null; } },
	});
	for (const source of ['Door', 'Crate', 'Door']) game.spawn(source);
	await settled();
	assert.deepEqual([named(game, 'Crate'), refusals(game).length, game.errors.length], [['Crate', 'Crate#2'], 1, 1]);
	game.dispose();
});

test('two that copy each other, and a listener that answers a copy with a copy, are stopped too', LIMIT, async () => {
	const other = (id, src) => ({ ...CRATE, id, active: false, components: { script: { files: [{ src }] } } });
	const each = await play([other('Hen', 'hen.js'), other('Egg', 'egg.js')], {
		'hen.js': class extends Behaviour { init() { this.game.spawn('Egg'); } },
		'egg.js': class extends Behaviour { init() { this.game.spawn('Hen'); } },
	});
	assert.ok(each.entities.size < 12, `${each.entities.size} of them`);
	assert.deepEqual(refusals(each).map((message) => message.split(' ')[0]).sort(), ['"Egg"', '"Hen"']);
	goesOn(each);
	each.dispose();

	const echo = await play([{ ...CRATE, components: {} }], {});
	echo.on('entity_created', () => echo.spawn('Crate'));
	echo.spawn('Crate');
	assert.deepEqual([named(echo, 'Crate').length, echo.errors.length], [2, 1]);
	echo.dispose();
});

test('who waited in `init` and then makes a copy is not taken for one that is being set up beside it', LIMIT, async () => {
	const prefab = (id, src) => ({ id, active: false, components: { script: { files: [{ src }] } } });
	const game = await play([prefab('Slow', 'slow.js'), prefab('Maker', 'maker.js')], {
		'slow.js': class extends Behaviour { async init() { for (let i = 0; i < 50; i++) await null; } },
		'maker.js': class extends Behaviour {
			async init() {
				await null;
				if (this.entity.id !== 'Maker') this.game.spawn('Slow', { id: 'Made' });
			}
		},
	});
	for (const source of ['Slow', 'Maker']) game.spawn(source);
	await settled();
	assert.deepEqual([game.entities.has('Made'), game.errors], [true, []]);
	game.dispose();
});

test('what makes sense is let through: a level made by a script, a splitting rock, a crew', LIMIT, async () => {
	const prefab = (id, src) => ({ id, active: false, components: src ? { script: { files: [{ src }] } } : {} });
	const game = await play([prefab('Chunk', 'chunk.js'), prefab('Tile', 'tile.js'), prefab('Lamp'), prefab('Rock', 'rock.js'), { id: 'Level', components: { script: { files: [{ src: 'level.js' }] } } }], {
		'level.js': class extends Behaviour { start() { for (let i = 0; i < 4; i++) this.game.spawn('Chunk', { id: `Chunk ${i}` }); } },
		'chunk.js': class extends Behaviour {
			async init() {
				if (this.entity.id === 'Chunk') return;
				await null; // Now all four are at it at once
				for (let i = 0; i < 100; i++) this.game.spawn('Tile', { id: `${this.entity.id} tile ${i}` });
			}
		},
		'tile.js': class extends Behaviour { init() { if (this.entity.id !== 'Tile') this.game.spawn('Lamp'); } },
		'rock.js': class extends Behaviour {
			split = false;
			fixedUpdate() {
				if (this.split) return;
				this.split = true;
				if (named(this.game, 'Rock').length < 16) for (let i = 0; i < 2; i++) this.game.spawn('Rock').setActive(true);
			}
		},
	});
	assert.deepEqual(game.errors, []);
	assert.equal([...game.entities.keys()].filter((id) => id.includes(' tile ')).length, 400);
	assert.equal(named(game, 'Lamp#').length, 400);
	game.find('Rock').setActive(true);
	for (let i = 0; i < 20; i++) {
		game.step(1);
		await settled();
	}
	assert.ok(named(game, 'Rock').length >= 16, 'a copy may copy its source once it is set up');
	assert.deepEqual(game.errors, []);
	game.dispose();
});

test('a script still waiting in `init` keeps nobody from copying what it is on', LIMIT, async () => {
	const game = await play([CRATE], { 'crate.js': class extends Behaviour { init() { return new Promise(() => {}); } } }, (made) => {
		// `init` would never end on the original, so it's the copies that wait.
		made.manifest.entities[1].active = false;
		made.manifest.entities[1].components.script.files = [];
	});
	game.find('Crate').def.components.script.files = [{ src: 'crate.js' }];
	for (let i = 0; i < 5; i++) {
		assert.ok(game.spawn('Crate', { position: [i * 3, 3, 0] }), `copy ${i}`);
		await settled();
		game.step(1);
	}
	assert.deepEqual(game.errors, []);
	game.dispose();
});

test('a game is full at some point: one error, nothing more is made, and it plays on', LIMIT, async () => {
	const game = await play([{ id: 'Bullet', active: false }, { id: 'Pod', active: false }, { id: 'Seed', parent: 'Pod' }], {});
	let made = 0;
	while (made <= MAX_ENTITIES && game.spawn('Bullet')) made += 1;
	assert.equal(game.entities.size, MAX_ENTITIES);
	assert.equal(made, MAX_ENTITIES - 4);
	assert.deepEqual([!!game.spawn('Bullet'), !!game.createEntity({ id: 'New' }), game.entities.has('New')], [false, false, false]);
	assert.equal(game.errors.length, 1);
	assert.match(game.errors[0].message, new RegExp(`^A copy of "Bullet" was not made: the game has ${MAX_ENTITIES} entities`));
	goesOn(game);

	// A pod is two: it needs room for both.
	game.find('Bullet#1').destroy();
	assert.equal(!!game.spawn('Pod'), false);
	assert.equal(game.entities.size, MAX_ENTITIES - 1);
	game.find('Bullet#2').destroy();
	assert.ok(game.spawn('Pod'));
	assert.equal(game.errors.length, 1);
	game.dispose();
});
