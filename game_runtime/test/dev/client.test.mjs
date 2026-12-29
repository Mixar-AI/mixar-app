// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { BridgeClient, bridgeSession, PageErrors } from '../../src/dev/client.js';
import { DevBridge } from '../../src/dev/index.js';
import { makeGame } from './helpers.mjs';

const at = (url) => new URL(url);

test('only a loopback page with a session is a playtest page', () => {
	assert.equal(bridgeSession(at('http://127.0.0.1:8000/t/?mxbridge=headless-a1')), 'headless-a1');
	assert.equal(bridgeSession(at('http://localhost:8000/t/?mxbridge=x')), 'x');
	for (const url of ['http://127.0.0.1:8000/t/', 'https://play.example/g/?mxbridge=x', 'http://127.0.0.1.example/?mxbridge=x', 'http://127.0.0.1/?mxbridge=a%2Fb', 'http://127.0.0.1/?mxbridge=']) {
		assert.equal(bridgeSession(at(url)), null, url);
	}
	assert.equal(bridgeSession(undefined), null);
});

test('under Node, and on any other page, the system has no client', async () => {
	const game = await makeGame({ systems: [DevBridge] }); // headless: skipped
	assert.equal(game.systems.size, 0);
	assert.equal(new DevBridge(game).client, null);
});

/** A server that hands out `commands` one per poll, then says the preview has stopped. */
function fakeServer(commands) {
	const log = { hellos: [], replies: [], polls: 0 };
	const queue = [...commands];
	const answer = (status, body = null) => ({ status, ok: status < 300, json: async () => body });
	log.fetch = async (url, options = {}) => {
		if (url.includes('/hello')) {
			log.hellos.push(JSON.parse(options.body));
			return answer(200, { ok: true });
		}
		if (url.includes('/reply')) {
			log.replies.push(JSON.parse(options.body));
			return answer(200, { ok: true });
		}
		log.polls += 1;
		const next = queue.shift();
		if (typeof next === 'number') return answer(next);
		return next ? answer(200, next) : answer(410);
	};
	return log;
}

test('hello, commands and replies, with state and errors on every reply', async () => {
	const game = await makeGame();
	const server = fakeServer([
		204,
		{ id: 1, cmd: 'start', args: { hold: true } },
		{ id: 2, cmd: 'run', args: { steps: [{ set: { throttle: 1 }, seconds: 1 }] } },
		{ id: 2, cmd: 'run', args: { steps: [{ set: { throttle: 1 }, seconds: 1 }] } }, // its reply got lost
		409,
		{ id: 3, cmd: 'eval', args: { code: '1' } },
		{ id: 4, cmd: 'constructor' },
	]);
	const client = new BridgeClient({ session: 'tab-1', fetch: server.fetch });
	client.attach(game);
	game.reportError(new Error('early'), 'test');
	await client.loop();
	assert.equal(server.hellos.length, 2); // the 409 asked for another
	assert.deepEqual([server.hellos[0].session, server.hellos[0].state, server.hellos[0].backend], ['tab-1', 'ready', 'webgl2']);
	assert.deepEqual(server.replies.map(({ id, ok }) => [id, ok]), [[1, true], [2, true], [2, true], [3, false], [4, false]]);
	assert.equal(server.replies[1].state, 'playing');
	assert.ok(Math.abs(game.find('Car').position.z - 10) < 0.2, 'the repeated command ran once');
	assert.match(server.replies[3].error, /no command "eval"/);
});

test('a page whose game never came says so, and one of ours closes itself when the server is gone', async () => {
	const server = fakeServer([{ id: 1, cmd: 'status' }]);
	let closed = 0;
	const errors = { merged: () => [{ message: 'game.json is not JSON', where: 'console' }] };
	const client = new BridgeClient({ session: 'headless-1', fetch: server.fetch, errors, close: () => (closed += 1) });
	await client.loop();
	assert.equal(server.replies[0].ok, false);
	assert.match(server.replies[0].error, /not loaded/);
	assert.equal(server.replies[0].state, 'loading');
	assert.equal(server.replies[0].errors[0].message, 'game.json is not JSON');
	assert.equal(closed, 1);
});

test('reload answers first', async () => {
	const server = fakeServer([{ id: 1, cmd: 'reload' }]);
	let answered = null;
	const client = new BridgeClient({ session: 'tab-1', fetch: server.fetch, location: { reload: () => (answered = server.replies.length) } });
	await client.loop();
	assert.equal(answered, 1);
	assert.equal(server.polls, 1);
});

test('page errors are collected once, short, and never twice with the game\'s own', async () => {
	const page = new EventTarget();
	const logged = [];
	page.location = at('http://127.0.0.1:8000/token/?mxbridge=x');
	page.console = { error: (...parts) => logged.push(parts) };
	const errors = new PageErrors(page);
	page.console.error('[mixar] Car.script: boom', new Error('boom'));
	page.console.error('[mixar] shell: game.json has no entities');
	page.console.error('[mixar] shell: game.json has no entities');
	page.dispatchEvent(Object.assign(new Event('unhandledrejection'), { reason: new Error('failed at http://127.0.0.1:8000/token/engine.js:3') }));
	const game = await makeGame();
	game.reportError(new Error('boom'), 'Car.script');
	assert.deepEqual(errors.merged(game).map((error) => error.message), ['boom', '[mixar] shell: game.json has no entities', 'failed at engine.js:3']);
	assert.equal(logged.length, 3);
});
