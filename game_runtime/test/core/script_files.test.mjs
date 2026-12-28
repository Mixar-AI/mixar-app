// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// "Play again" with scripts that keep things at the top of their file: real files, imported the way the page does.

import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';
import * as THREE from 'three/webgpu';

import { runGlobalScripts } from '../../src/core/script.js';
import { ScriptFiles } from '../../src/core/script_files.js';
import { Game, defaultRegistry, normalizeManifest } from '../../src/index.js';

const MIXAR = new URL('../../src/index.js', import.meta.url).href;
const SCRIPTS = {
	// Global: a variable, a listener and an action.
	'script_race.js': `
		import { registerAction } from '${MIXAR}';
		let starts = 0;
		registerAction('test_start', (game) => game.vars.set('action_starts', starts));
		export default (game) => {
			starts += 1;
			game.vars.set('starts', starts);
			game.on('lap', () => game.vars.add('heard', 1));
		};`,
	// On two entities, with a component of its own that reads the same variable.
	'script_laps.js': `
		import { Behaviour, Component, registerComponent } from '${MIXAR}';
		let laps = 0;
		const owners = new Set();
		registerComponent(class extends Component {
			static type = 'test_board';
			fixedUpdate() { this.game.vars.set('board', laps); }
		});
		export default class Laps extends Behaviour {
			start() {
				owners.add(this.entity);
				this.game.on('lap', () => this.game.vars.set('laps', (laps += 1)));
			}
			snapshot() { return { laps, owners: owners.size }; }
		}`,
};
const script = (id, src) => ({ id, components: { script: { files: [{ src }] } } });
const MANIFEST = {
	format: 'mixar.game/1',
	scripts: ['script_race.js'],
	entities: [script('Red', 'script_laps.js'), script('Blue', 'script_laps.js'), { id: 'Board', components: { test_board: {} } }],
};

const folders = [];
async function folder(files) {
	const made = await mkdtemp(path.join(os.tmpdir(), 'mixar-scripts-'));
	folders.push(made);
	for (const [name, text] of Object.entries(files)) await writeFile(path.join(made, name), text);
	return { path: made, url: pathToFileURL(`${made}/`).href };
}
after(async () => {
	defaultRegistry.actions.delete('test_start');
	defaultRegistry.components.delete('test_board');
	for (const made of folders) await rm(made, { recursive: true, force: true });
});

/** One run of a game, as the shell makes it (core/boot.js): the scripts, then the Game, then the global ones. */
async function run(scripts, raw = MANIFEST) {
	const { manifest } = normalizeManifest(raw);
	const importScript = await scripts.load(manifest);
	const game = new Game(manifest, { headless: true, scene: new THREE.Scene(), platform: { importScript } });
	await runGlobalScripts(game);
	await game.init();
	game.start();
	return game;
}

/** Two laps, and all that the scripts say of them. */
function twoLaps(game) {
	game.emit('lap');
	game.emit('lap');
	game.runActions([{ do: 'test_start' }]);
	game.step(1);
	const { starts, heard, laps, board, action_starts } = game.vars.all();
	return { starts, heard, laps, board, action_starts, red: game.find('Red').snapshot().components.script, errors: game.errors };
}

test('what a script keeps at the top of its file starts from nothing after a restart', async () => {
	const { url } = await folder(SCRIPTS);
	const scripts = new ScriptFiles(url);
	const first = await run(scripts);
	const wanted = {
		starts: 1, heard: 2, laps: 4, board: 4, action_starts: 1, // Red and Blue count into the one variable
		red: { 'script_laps.js': { laps: 4, owners: 2 } }, errors: [],
	};
	assert.deepEqual(twoLaps(first), wanted);

	let old = first;
	for (const time of ['second', 'third']) {
		old.dispose();
		const game = await run(scripts);
		assert.deepEqual(twoLaps(game), wanted, `the ${time} time`);

		// Nothing of the last run is left to hear or do anything, there or here.
		assert.equal(old._components.length + old.entities.size + old.systems.size, 0);
		assert.deepEqual([...old.events._map.values()].flat(), []);
		old.emit('lap');
		game.step(1);
		assert.deepEqual([old.vars.get('laps'), game.vars.get('laps'), game.vars.get('board')], [4, 4, 4]);
		old = game;
	}
	old.dispose();
});

test('within one run a file is one module, whoever asks for it and when', async () => {
	const { url } = await folder(SCRIPTS);
	const scripts = new ScriptFiles(url);
	const { manifest } = normalizeManifest(MANIFEST);
	const one = await scripts.load(manifest);
	const two = await scripts.load(manifest);
	const module = await one('script_laps.js');
	assert.equal(await one('script_laps.js'), module, 'also when an old game asks after the new one started');
	assert.notEqual(await two('script_laps.js'), module);
	// Another shell on the same page, as `__mixar.boot()` makes, does not get the first one's modules either.
	const other = await new ScriptFiles(url).load(manifest);
	assert.ok(![module, await two('script_laps.js')].includes(await other('script_laps.js')));
});

test('a file that cannot be had again leaves the game with the module it has', async (t) => {
	const { url, path: at } = await folder(SCRIPTS);
	const warn = t.mock.method(console, 'warn', () => {});
	const scripts = new ScriptFiles(url);
	const first = await run(scripts);
	twoLaps(first);
	first.dispose();
	await rm(path.join(at, 'script_laps.js'));
	const second = await run(scripts);
	const said = twoLaps(second);
	assert.deepEqual([said.starts, said.laps, said.board, said.errors], [1, 8, 8, []], 'one goes on counting, and still works');
	assert.equal(warn.mock.callCount(), 1);
	assert.match(warn.mock.calls[0].arguments[0], /script_laps\.js could not be loaded again/);
	second.dispose();
});

test('a script that never loaded is one error, and is tried again with the next run', async () => {
	const { url, path: at } = await folder({ 'script_race.js': SCRIPTS['script_race.js'] });
	const scripts = new ScriptFiles(url);
	const raw = { ...MANIFEST, entities: [script('Red', 'script_laps.js')] };
	const first = await run(scripts, raw);
	assert.deepEqual(first.errors.map(({ where }) => where), ['Red.script(script_laps.js).init']);
	first.dispose();
	await writeFile(path.join(at, 'script_laps.js'), SCRIPTS['script_laps.js']);
	const second = await run(scripts, raw);
	assert.deepEqual([twoLaps(second).laps, second.errors], [2, []]);
	second.dispose();

	const importScript = await scripts.load(normalizeManifest(raw).manifest);
	await assert.rejects(importScript('../secrets.js'), /not a file in the game's folder/);
});
