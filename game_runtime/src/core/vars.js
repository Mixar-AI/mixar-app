// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * The game's named values: score, lap, health, anything a script wants the
 * HUD or a playtest to see. Every change emits `var_changed`
 * `{ name, value, previous }` on the game.
 */
export class Vars {
	constructor(game) {
		this._game = game;
		this._values = new Map();
	}

	get(name, fallback = 0) {
		return this._values.has(name) ? this._values.get(name) : fallback;
	}

	set(name, value) {
		const previous = this._values.get(name);
		if (previous === value) return value;
		this._values.set(name, value);
		this._game.events.emit('var_changed', { name, value, previous });
		return value;
	}

	/** Add to a number (a missing value counts as 0). */
	add(name, amount = 1) {
		return this.set(name, (Number(this.get(name, 0)) || 0) + amount);
	}

	has(name) {
		return this._values.has(name);
	}

	all() {
		return Object.fromEntries(this._values);
	}
}
