// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * A small event emitter. A listener that throws never stops the others: the
 * error goes to `onError` (the game's error log) and the emit carries on.
 */
export class Emitter {
	constructor(onError = null) {
		this._map = new Map();
		this._onError = onError;
	}

	/** Listen. Returns a function that stops listening. */
	on(name, fn) {
		let list = this._map.get(name);
		if (!list) this._map.set(name, (list = []));
		list.push(fn);
		return () => this.off(name, fn);
	}

	once(name, fn) {
		const stop = this.on(name, (payload) => {
			stop();
			fn(payload);
		});
		return stop;
	}

	off(name, fn) {
		const list = this._map.get(name);
		if (!list) return;
		const at = list.indexOf(fn);
		if (at >= 0) list.splice(at, 1);
	}

	emit(name, payload) {
		const list = this._map.get(name);
		if (!list || list.length === 0) return;
		for (const fn of list.slice()) {
			try {
				fn(payload);
			} catch (error) {
				if (this._onError) this._onError(error, `event:${name}`);
				else throw error;
			}
		}
	}

	clear() {
		this._map.clear();
	}
}
