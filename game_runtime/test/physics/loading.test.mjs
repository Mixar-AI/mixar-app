// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';

import { loadRapier } from '../../src/physics/rapier.js';
import { LIMIT } from './helpers.mjs';

test('Rapier loads once, with nothing on the console, and leaves the console as it was', LIMIT, async () => {
	const { warn } = console;
	const said = [];
	const listening = (...args) => said.push(args);
	console.warn = listening;
	try {
		const loading = loadRapier();
		const first = await loading;
		assert.ok(console.warn === listening, 'its own console.warn is back');
		assert.ok((await loadRapier()) === first);
		assert.match(first.version(), /^0\.17\./);
	} finally {
		console.warn = warn;
	}
	assert.deepEqual(said, []);
});
