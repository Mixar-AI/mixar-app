// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { FILE_NAME } from './manifest.js';
import { preloadScripts } from './script.js';

/** How many times a game was started on this page. The page keeps modules, so the page's count it is. */
let runs = 0;

/**
 * A game's script files, run afresh each time the game starts over.
 *
 * A page runs a module once per URL and hands out the same one ever after, so
 * what a script keeps in a variable at the top of its file would live through
 * a restart. Every run after the first asks for `script_x.js?run=2` and so on:
 * the same file to any host, another module to the page.
 */
export class ScriptFiles {
	/** `baseUrl`: the build folder's, with the slash. */
	constructor(baseUrl) {
		this.baseUrl = baseUrl;
		this._last = new Map();
	}

	/**
	 * Import every script a manifest names, for one run of the game. Resolves to
	 * that run's `importScript(src)`, which gives each file one module however
	 * many entities use it. Await it before the Game is made: `registerComponent`
	 * at the top of a script adds to the registry the Game copies.
	 */
	async load(manifest) {
		const query = ++runs > 1 ? `?run=${runs}` : '';
		const files = new Map();
		const importScript = (src) => {
			if (!files.has(src)) files.set(src, this._import(src, query));
			return files.get(src);
		};
		await preloadScripts(manifest, importScript);
		return importScript;
	}

	async _import(src, query) {
		if (!FILE_NAME.test(src)) throw new Error(`"${src}" is not a file in the game's folder`);
		try {
			const module = await import(new URL(src, this.baseUrl).href + query);
			this._last.set(src, module);
			return module;
		} catch (error) {
			// Offline, or the game was taken down since: play on with the module there is, whatever it remembers.
			const last = this._last.get(src);
			if (!last) throw error;
			console.warn(`[mixar] ${src} could not be loaded again, so what it keeps at the top of its file stays: ${error.message}`);
			return last;
		}
	}
}
