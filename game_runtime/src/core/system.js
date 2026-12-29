// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * A game-wide service: physics, input, camera, ui, audio, rules, render.
 * One instance per game, reachable as `game.systems.get(id)` and, for the
 * built-in ids, as `game.physics`, `game.input`, `game.camera`, `game.ui`,
 * `game.audio`, `game.rules`, `game.render`.
 *
 * Hooks are the same as a Component's (see component.js for the order).
 */
export class System {
	/** Unique id, e.g. "physics". Required on every subclass. */
	static id = '';
	/** Lower initialises and runs first. Built-ins: input 10, physics 100, rules 200, audio 300, camera 900, ui 950, render 1000. */
	static order = 500;
	/** True for systems that keep running while the game is paused, on the title screen or over (input, camera, ui, audio, render). */
	static runsWhenPaused = false;
	/** False for systems that need a browser (DOM, WebAudio, a canvas): they are skipped when the game is headless. */
	static headless = true;

	constructor(game) {
		this.game = game;
		this.enabled = true;
	}

	/** Once, before any entity or component exists. May be async. */
	init() {}
	/** Once, after every component's init. May be async. */
	ready() {}
	start() {}
	fixedUpdate(_dt) {}
	postPhysics(_dt) {}
	update(_dt, _alpha) {}
	lateUpdate(_dt) {}
	snapshot() {
		return null;
	}
	dispose() {}
}
