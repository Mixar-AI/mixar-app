// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { install as installInput } from '../../src/input/index.js';
import { install as installRules } from '../../src/rules/index.js';
import { hudHidden } from '../../src/ui/flow.js';
import { install as installUi } from '../../src/ui/index.js';
import { UI_CSS } from '../../src/ui/styles.js';
import { PLAYER } from '../gameplay/fixtures.mjs';
import { makePage } from './page.mjs';

let page;
before(() => (page = makePage()));
after(() => page.restore());

/** A game with its real overlay on a page that only remembers. */
async function make(manifest = {}, storage = null) {
	const registry = new Registry();
	installInput(registry);
	installRules(registry);
	installUi(registry);
	const container = document.createElement('div');
	const platform = { container, storage };
	const game = new Game({ format: 'mixar.game/1', title: 'Test', entities: [PLAYER], ...manifest }, { registry, scene: new THREE.Scene(), platform });
	await game.init();
	const at = (name) => container.find(name);
	return { game, at, dim: () => at('mx-hud').classList.contains('mx-dim') };
}
const frames = (game, count) => {
	for (let i = 0; i < count; i++) game.frame(1 / 60);
};

test('the HUD is out of sight behind every screen, and only then', () => {
	assert.equal(hudHidden('playing', null), false);
	for (const screen of ['title', 'pause', 'win', 'lose', 'shop']) assert.equal(hudHidden('playing', screen), true, screen);
	assert.equal(hudHidden('ready', null), true);
	assert.equal(hudHidden('won', null), false, 'the finish stays in view until its screen comes up');
});

test('hidden is hidden at once, not faded: a screen is see-through', () => {
	const rule = /\.mx-hud\.mx-dim \{([^}]*)\}/.exec(UI_CSS)[1];
	assert.match(rule, /visibility: hidden/);
	assert.match(rule, /transition: none/);
	assert.doesNotMatch(UI_CSS, /visibility: visible/, 'a child that shows itself would show through');
});

test('an end screen takes the controls and the score away in the moment it comes up, with no further frame', async () => {
	for (const [end, screen] of [['win', 'win'], ['lose', 'lose']]) {
		const { game, at, dim } = await make();
		game.start();
		frames(game, 10);
		assert.equal(dim(), false);
		assert.equal(at('mx-hint').hidden, false);
		assert.match(at('mx-hint').textContent, /W/);
		game[end]({ message: 'Done' });
		// How to play goes with the end of play; the rest of the HUD stays for the finish.
		assert.equal(at('mx-hint').classList.contains('mx-gone'), true);
		assert.equal(dim(), false);
		game.ui.showScreen(screen, { message: 'Done' });
		assert.equal(dim(), true, 'without waiting for a frame');
		assert.ok(at('mx-screen'));
		game.dispose();
	}
});

test('the screen comes by itself a moment after the end', async () => {
	const { game, at, dim } = await make();
	game.start();
	frames(game, 5);
	game.win({ message: 'You made it' });
	frames(game, 30);
	assert.equal(at('mx-screen'), null);
	frames(game, 40);
	assert.match(at('mx-screen').textContent, /You made it.*Play again/);
	assert.doesNotMatch(at('mx-screen').textContent, /Move|Jump/, 'no controls on an end screen');
	assert.equal(dim(), true);
});

test('a score attack ends on "Time\'s up", the score and the best one', async () => {
	const kept = new Map();
	const storage = { get: (name, fallback) => kept.get(name) ?? fallback, set: (name, value) => kept.set(name, value) };
	const ends = async (score, manifest = { player: null, entities: [], rules: { mode: 'free', time_limit: 1, on_time_up: 'win' } }) => {
		const { game, at } = await make(manifest, storage);
		game.start();
		game.vars.set('score', score);
		frames(game, 130);
		const text = at('mx-screen').textContent;
		assert.deepEqual(game.errors, []);
		game.dispose();
		return text;
	};
	assert.match(await ends(0), /Time's up.*Score\s*0/, 'nothing hit is a result too');
	assert.match(await ends(6), /Time's up.*Score\s*6.*New best\s*6/);
	const worse = await ends(4);
	assert.match(worse, /Time's up.*Score\s*4.*Best\s*6/);
	assert.doesNotMatch(worse, /New best|Time\s*\d/, 'the whole time is no result');
});

test('with no end screen the hint still goes, and the actions of the end can say something', async () => {
	const { game, at, dim } = await make({ screens: { win: false }, rules: { on_win: [] } });
	game.start();
	frames(game, 5);
	game.win();
	game.ui.message('Well done', 3);
	frames(game, 90);
	assert.equal(at('mx-screen'), null);
	assert.equal(dim(), false);
	assert.equal(at('mx-hint').classList.contains('mx-gone'), true);
	assert.equal(at('mx-message').classList.contains('mx-on'), true);
});

test('a pause hides a message and gives it back', async () => {
	const { game, at, dim } = await make({ screens: { title: false, pause: true } });
	game.start();
	game.ui.message('Find the key', 2);
	frames(game, 10);
	game.pause();
	assert.equal(dim(), true, 'without waiting for a frame');
	frames(game, 300);
	game.resume();
	assert.equal(dim(), false);
	frames(game, 1);
	assert.equal(at('mx-message').classList.contains('mx-on'), true);
	assert.equal(at('mx-message').textContent, 'Find the key');
	assert.equal(at('mx-hint').classList.contains('mx-gone'), false);
});

test('text from a manifest stays text', async () => {
	const nasty = '<img src=x onerror=alert(1)>';
	const { game, at } = await make({ title: nasty, description: nasty, screens: { title: true }, hud: { hint: nasty, vars: { gold: nasty } } });
	game.ui.message(nasty);
	assert.equal(at('mx-screen').children[0].textContent, nasty);
	assert.equal(at('mx-hint').textContent, nasty);
	assert.equal(at('mx-message').textContent, nasty);
	game.ui.setHud('note', nasty);
	game.ui.showScreen('shop', { title: nasty, text: nasty, rows: [{ label: nasty, value: nasty }], buttons: [{ label: nasty }] });
	assert.equal(at('mx-item').textContent, nasty);
});
