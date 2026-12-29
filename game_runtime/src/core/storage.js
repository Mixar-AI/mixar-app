// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * What the shell hands the game as `platform.storage`: values that survive a
 * reload (best times, a mute switch), kept as JSON under one prefix. A
 * published game can run where the browser refuses storage; then the values
 * last only as long as the page.
 */
export function makeStorage(prefix) {
	const memory = new Map();
	const key = (name) => `mixar.${prefix}.${name}`;
	return {
		get(name, fallback = null) {
			let raw = null;
			try {
				raw = globalThis.localStorage.getItem(key(name));
			} catch {
				raw = null;
			}
			if (raw === null || raw === undefined) raw = memory.get(name) ?? null;
			if (raw === null) return fallback;
			try {
				return JSON.parse(raw);
			} catch {
				return fallback;
			}
		},
		set(name, value) {
			const raw = JSON.stringify(value);
			if (raw === undefined) return;
			memory.set(name, raw);
			try {
				globalThis.localStorage.setItem(key(name), raw);
			} catch {
				// Kept in memory only.
			}
		},
		remove(name) {
			memory.delete(name);
			try {
				globalThis.localStorage.removeItem(key(name));
			} catch {
				// Nothing was stored.
			}
		},
	};
}
