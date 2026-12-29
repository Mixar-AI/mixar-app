// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { pointAt, takeAim } from './aim.js';

const holds = new WeakMap();

/** The one hold of a game. */
export function holdOf(game) {
	let hold = holds.get(game);
	if (!hold) holds.set(game, (hold = new Hold(game)));
	return hold;
}

/**
 * Takes a game off the page's own loop, so that a playtest alone decides when
 * it moves: while held, the shell's `game.frame(dt)` does nothing and
 * `advance(dt)` runs a real frame. A page in the middle of a command still
 * draws nothing, so nothing is drawn per simulated frame either.
 *
 * It runs whole frames, not `game.step`: scripts and movers work in `update`,
 * the camera follows in `lateUpdate`, and physics writes its results into the
 * objects once per frame. After fixed steps alone, a snapshot and a screenshot
 * would both show a game that never moved.
 */
class Hold {
	constructor(game) {
		this.game = game;
		this.held = false;
		/** The virtual inputs this bridge has set and not yet let go. */
		this.inputs = new Set();
		/** What the pointer is kept on: an entity's id, a place in the view, or null when it is the player's. */
		this.aim = null;
		/** Where every entity was when the playtest began: { id: [x, y, z] }. */
		this.baseline = null;
		this._render = true;
	}

	engage() {
		if (this.held) return;
		this.held = true;
		this.game.frame = () => {}; // over the prototype's; `release` uncovers it
		if (this.game.render) {
			this._render = this.game.render.enabled;
			this.game.render.enabled = false;
		}
	}

	advance(seconds) {
		const { game } = this;
		// Whatever it aims at may have moved, and the view too.
		if (this.aim !== null) pointAt(game, this.aim);
		Object.getPrototypeOf(game).frame.call(game, seconds);
		// The renderer does this on every drawn frame, and scripts read world matrices.
		if (game.scene && game.scene.updateMatrixWorld) game.scene.updateMatrixWorld();
	}

	/** Give the game back to the page and let go of every input. */
	release() {
		this.clearInputs();
		this.baseline = null;
		if (!this.held) return;
		this.held = false;
		delete this.game.frame;
		if (this.game.render) this.game.render.enabled = this._render;
	}

	/** `set`: { action: value | null }. A value stays until it is changed or null. */
	setInputs(set) {
		const { input } = this.game;
		const entries = Object.entries(set || {});
		if (entries.length === 0) return;
		if (!input || typeof input.setVirtual !== 'function') throw new Error('This game has no input system, so nothing can be pressed');
		for (const [name, raw] of entries) {
			const value = typeof raw === 'boolean' ? Number(raw) : raw;
			if (value !== null && !Number.isFinite(value)) throw new Error(`Input "${name}" needs a number or null`);
			input.setVirtual(name, value);
			if (value === null) this.inputs.delete(name);
			else this.inputs.add(name);
		}
	}

	/** Aim from now on, following what moves; null lets go. Returns what there is to see there (see aim.js). */
	aimAt(aim) {
		if (aim === null) {
			if (this.aim !== null) this.game.input.setPointer(null);
			this.aim = null;
			return null;
		}
		const seen = takeAim(this.game, aim);
		this.aim = aim;
		return seen;
	}

	clearInputs() {
		this.aimAt(null);
		const { input } = this.game;
		if (input && typeof input.setVirtual === 'function') for (const name of this.inputs) input.setVirtual(name, null);
		this.inputs.clear();
	}
}
