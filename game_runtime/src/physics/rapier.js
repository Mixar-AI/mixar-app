// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

const PACKAGE = '@dimforge/rapier3d-compat';
let loading = null;

/** Rapier, loaded and initialised once however many games a page makes. */
export function loadRapier() {
	loading ||= load().catch((error) => {
		loading = null;
		throw error;
	});
	return loading;
}

async function load() {
	let module;
	try {
		module = await import('@dimforge/rapier3d-compat');
	} catch (error) {
		// Node resolves the bare name to a CommonJS file inside a "type": "module" package and refuses it. Only the
		// tests run there. The path is put together so that a bundler leaves it alone: a page never gets here.
		if (typeof window !== 'undefined') throw error;
		module = await import([PACKAGE, 'rapier.es.js'].join('/'));
	}
	const RAPIER = module.default ?? module;
	await start(RAPIER);
	return RAPIER;
}

/**
 * `init()` takes no arguments, and in 0.17.3 it hands its own wasm to its loader in a way that loader calls deprecated, so
 * every page would start with a warning nobody can act on. The loader says so before `init` returns: only that one line is
 * dropped, and only until then.
 */
function start(RAPIER) {
	const { warn } = console;
	console.warn = (...args) => {
		if (!String(args[0]).startsWith('using deprecated parameters for the initialization function')) warn.apply(console, args);
	};
	try {
		return RAPIER.init();
	} finally {
		console.warn = warn;
	}
}
