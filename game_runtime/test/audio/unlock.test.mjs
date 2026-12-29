// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';

import { allowsSound, currentContext } from '../../src/audio/output.js';
import { made, open, play as make, press, started } from './page.mjs';

// One page for the whole file, as in a browser: the context, once made, stays.
beforeEach(open);
let game = null;
afterEach(() => game && game.dispose());

test('which events let a page speak', () => {
	assert.equal(allowsSound({ isTrusted: true }, { userActivation: { isActive: true } }), true);
	assert.equal(allowsSound({ isTrusted: true }, { userActivation: { isActive: false } }), false, 'Escape, Shift, a finger coming down');
	assert.equal(allowsSound({ isTrusted: true }, {}), true, 'a browser that does not say');
	assert.equal(allowsSound({ isTrusted: false }, {}), false, 'a script\'s own event');
	assert.equal(allowsSound(undefined, {}), false);
});

test('before the player\'s first gesture nothing is made, started or logged, whatever the game plays', async (t) => {
	const warn = t.mock.method(console, 'warn', () => {});
	const error = t.mock.method(console, 'error', () => {});
	game = await make([{ id: 'music', components: { sound: { name: 'checkpoint', autoplay: true, loop: true } } }]);
	for (let i = 0; i < 120; i++) {
		if (i % 10 === 0) for (const name of ['pointerdown', 'keydown', 'touchend', 'click']) press(name, false);
		game.audio.play('pickup');
		game.frame(1 / 60);
	}
	assert.deepEqual([made.length, started.length, currentContext()], [0, 0, null]);
	assert.deepEqual([warn.mock.callCount(), error.mock.callCount(), game.errors.length], [0, 0, 0]);
	assert.equal(game.audio.snapshot().running, false);
});

test('the first real gesture makes one context, starts what was waiting, and later presses make no other', async () => {
	game = await make([{ id: 'music', components: { sound: { name: 'checkpoint', autoplay: true } } }]);
	press('keydown', false);
	assert.equal(made.length, 0);
	press('keydown', true);
	assert.deepEqual(made, [{ allowed: true }]);
	assert.equal(game.audio.snapshot().running, true);
	assert.ok(started.length > 0, 'the music that was waiting');
	started.length = 0;
	game.audio.play('click');
	assert.ok(started.length > 0);
	for (let i = 0; i < 5; i++) press('click', true);
	assert.equal(made.length, 1);
	assert.equal(currentContext().resumes, 1, 'a running context is left alone');
});

test('a game that starts again speaks at once; a context put to sleep wakes with the next press', async () => {
	game = await make();
	assert.equal(game.audio.snapshot().running, true);
	currentContext().state = 'interrupted'; // a phone call
	press('keydown', false);
	assert.equal(currentContext().state, 'interrupted');
	press('touchend', true);
	assert.equal(currentContext().state, 'running');
	assert.equal(made.length, 1);
});
