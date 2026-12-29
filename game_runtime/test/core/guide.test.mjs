// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The agent writes games from the guide, so what the guide shows has to run.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { normalizeManifest } from '../../src/core/manifest.js';
import { preloadScripts, runGlobalScripts } from '../../src/core/script.js';
import { Game, defaultRegistry } from '../../src/index.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { install as installRules } from '../../src/rules/index.js';
import { makeGame as makeSeen, makeView } from '../input/view.mjs';

const GUIDE = new URL('../../../src/scripts/mixar/modules/game_engine/core/guide/', import.meta.url);
const ENGINE = new URL('../../src/index.js', import.meta.url).href;
const blocks = (text, language) => [...text.matchAll(new RegExp(`\`\`\`${language}\\n([\\s\\S]*?)\`\`\``, 'g'))].map((match) => match[1]);

const scripting = await readFile(new URL('scripting.md', GUIDE), 'utf8');
const [, door, guard, waves, gallery] = blocks(scripting, 'js');
const load = (code) => import(`data:text/javascript,${encodeURIComponent(code.replace("from 'mixar'", `from '${ENGINE}'`))}`);

/** A game made the way the shell makes one, with these scripts. */
async function play(sources, raw) {
	const { manifest, errors, warnings } = normalizeManifest({ format: 'mixar.game/1', ...raw });
	assert.deepEqual([errors, warnings], [[], []]);
	const importScript = (src) => load(sources[src]);
	await preloadScripts(manifest, importScript);
	const game = new Game(manifest, { headless: true, scene: new THREE.Scene(), platform: { importScript } });
	await runGlobalScripts(game);
	await game.init();
	game.start();
	return game;
}
const box = (id, position, size, body, more = {}) => ({ id, primitive: { shape: 'box', size }, transform: { position }, components: { body, ...more } });
const ground = box('Ground', [0, -0.5, 0], [60, 1, 60], {});
const player = box('Hero', [0, 0.5, 3], [1, 1, 1], { type: 'dynamic' });
player.tags = ['player'];
const script = (src, props) => ({ script: { files: [{ src, props }] } });

test('every script in the guide loads', async () => {
	for (const code of blocks(scripting, 'js')) assert.equal(typeof (await load(code)).default, 'function');
});

test('example 1: the door opens and shuts for a player in reach', async () => {
	const game = await play({ 'script_door.js': door }, { entities: [ground, player, box('Door', [0, 1.5, 0], [2, 3, 0.2], {}, script('script_door.js', { height: 2 }))] });
	const press = () => {
		game.input.setVirtual('interact', 1);
		game.step(2);
		game.input.setVirtual('interact', 0);
		game.step(240);
	};
	press();
	assert.ok(Math.abs(game.find('Door').position.y - 3.5) < 1e-6);
	press();
	assert.ok(Math.abs(game.find('Door').position.y - 1.5) < 1e-6);
	game.physics.teleport(game.player, [0, 0.5, 20]);
	press();
	assert.ok(Math.abs(game.find('Door').position.y - 1.5) < 1e-6);
	assert.deepEqual(game.errors, []);
	game.dispose();
});

test('example 2: the guard goes for a player it can see, and catches them', async () => {
	const guarded = (extra) => play({ 'script_guard.js': guard }, {
		entities: [ground, player, box('Guard', [0, 0.5, -6], [1, 1, 1], { type: 'dynamic', lock_rotation: true }, script('script_guard.js')), ...extra],
	});
	const open = await guarded([]);
	open.step(600);
	assert.equal(open.state, 'lost');
	assert.deepEqual(open.errors, []);
	open.dispose();
	const walled = await guarded([box('Wall', [0, 2, -2], [30, 4, 0.5], {})]);
	walled.step(600);
	assert.equal(walled.state, 'playing');
	assert.equal(walled.find('Guard').snapshot().components.script['script_guard.js'].sees, false);
	walled.dispose();
});

test('example 3: the action, the component and the waves', async () => {
	try {
		const crate = { ...box('Crate', [0, -20, 0], [1, 1, 1], { type: 'dynamic' }), active: false };
		const game = await play({ 'script_waves.js': waves }, { scripts: ['script_waves.js'], entities: [ground, player, crate, { id: 'Lamp', components: { pulse: {} } }] });
		const said = [];
		game.on('message', ({ text }) => said.push(text));
		for (let i = 0; i < 3; i++) game.emit('collected', {});
		assert.deepEqual(said, ['Wave 1']);
		await new Promise((resolve) => setTimeout(resolve, 0));
		const copy = game.find('Crate#1');
		assert.ok(copy.active);
		for (let i = 0; i < 240; i++) game.frame(1 / 60);
		assert.ok(Math.abs(copy.position.y - 0.5) < 0.1, `the crate landed (${copy.position.y})`);
		assert.notEqual(game.find('Lamp').object3d.scale.x, 1);
		assert.deepEqual(game.errors, []);
		game.dispose();
	} finally {
		defaultRegistry.components.delete('pulse');
		defaultRegistry.actions.delete('drop_crate');
	}
});

test('example 4: a shot at a duck that moves scores, and the duck is back three seconds later, in the next game as well', async () => {
	const view = makeView();
	try {
		const eye = new THREE.PerspectiveCamera(60);
		eye.position.set(0, 1, 10);
		const { manifest, errors } = normalizeManifest({
			format: 'mixar.game/1', player: null, screens: { title: false }, input: { pointer: 'aim' }, camera: { mode: 'fixed', node: 'Eye' }, scripts: ['script_gallery.js'],
			entities: [{ id: 'Duck', tags: ['target'], primitive: { shape: 'box', size: [1, 1, 1] }, transform: { position: [-4, 1, 0] }, components: { mover: { to: [8, 0, 0], speed: 2 } } }],
		});
		assert.deepEqual(errors, []);
		for (let round = 0; round < 2; round++) {
			const importScript = () => load(`${gallery}// ${round}`); // a restart runs the file again
			const game = await makeSeen(view, manifest, { installs: [installRules, installGameplay], scripts: runGlobalScripts, platform: { importScript, nodes: new Map([['Eye', eye]]) } });
			const frames = (count) => {
				for (let i = 0; i < count; i++) game.frame(1 / 60);
			};
			const duck = game.find('Duck');
			const click = (x, y) => {
				view.at('pointerdown', x, y);
				view.at('pointerup', x, y);
				frames(1);
				return [game.vars.get('shots', 0), game.vars.get('score', 0), duck.active];
			};
			frames(60);
			assert.deepEqual(click(0.9, 0.9), [1, 0, true]);
			const { x, y } = game.camera.project(duck);
			assert.deepEqual(click(x, y), [2, 10, false]);
			assert.deepEqual(click(x, y), [3, 10, false], 'what is switched off is not hit twice');
			frames(170);
			assert.equal(duck.active, false);
			frames(20);
			assert.equal(duck.active, true);
			assert.deepEqual(game.errors, []);
			game.dispose();
		}
	} finally {
		view.restore();
		defaultRegistry.systems.delete('gallery');
	}
});

test('the manifest topic shows the real defaults', async () => {
	const text = await readFile(new URL('manifest.md', GUIDE), 'utf8');
	const { manifest } = normalizeManifest({ format: 'mixar.game/1' });
	const { sun, ...render } = manifest.settings.render;
	const { auto, ...shown } = sun;
	assert.equal(auto, true);
	assert.deepEqual(JSON.parse(blocks(text, 'json')[1]), { ...manifest.settings, render: { ...render, sun: shown } });
	const inline = (marker) => JSON.parse(text.slice(text.indexOf(marker)).match(/`(\{.*?\})`/)[1]);
	assert.deepEqual(inline('## `rules`'), manifest.rules);
	assert.deepEqual(inline('- `screens`:'), manifest.screens);
	for (const [key, value] of Object.entries(inline('- `theme`:'))) assert.equal(manifest.theme[key], value);
	const [entities] = blocks(text, 'json').slice(2);
	assert.deepEqual(normalizeManifest({ format: 'mixar.game/1', entities: JSON.parse(entities) }).errors, []);
});
