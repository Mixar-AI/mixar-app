// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { carrierOf } from '../core/family.js';
import { System } from '../core/system.js';

/**
 * Timers in game time, for things that must happen later even though the
 * entity they belong to is switched off meanwhile (a coin that comes back).
 */
export class GameplaySystem extends System {
	static id = 'gameplay';
	static order = 210;

	constructor(game) {
		super(game);
		this._timers = [];
	}

	/**
	 * Call `fn` after `seconds` of play. Returns a function that cancels it. A timer that belongs to an `entity` stands still
	 * while something that sits above it is switched off, and is dropped when the entity is destroyed.
	 */
	after(seconds, fn, entity = null) {
		const timer = { left: seconds, fn, entity };
		this._timers.push(timer);
		return () => {
			const at = this._timers.indexOf(timer);
			if (at >= 0) this._timers.splice(at, 1);
		};
	}

	fixedUpdate(dt) {
		if (!this._timers.length) return;
		this._timers = this._timers.filter(({ entity }) => !entity?.destroyed);
		const due = [];
		for (const timer of this._timers) {
			const above = timer.entity && carrierOf(timer.entity);
			if (above && !above.active) continue;
			if ((timer.left -= dt) <= 1e-9) due.push(timer);
		}
		if (!due.length) return;
		this._timers = this._timers.filter((timer) => !due.includes(timer));
		for (const { fn } of due) {
			try {
				fn();
			} catch (error) {
				this.game.reportError(error, 'timer');
			}
		}
	}

	dispose() {
		this._timers = [];
	}
}
