// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * What the engine knows how to make: component classes by manifest key,
 * system classes by id, and actions by name. Each engine package fills it
 * from its `install(registry)` (see src/index.js); a game's own scripts may
 * add to it before the game initialises.
 */
export class Registry {
	constructor() {
		this.components = new Map();
		this.systems = new Map();
		this.actions = new Map();
	}

	registerComponent(cls) {
		if (!cls || !cls.type) throw new Error('registerComponent: the class needs a static `type`');
		this.components.set(cls.type, cls);
		return cls;
	}

	registerSystem(cls) {
		if (!cls || !cls.id) throw new Error('registerSystem: the class needs a static `id`');
		this.systems.set(cls.id, cls);
		return cls;
	}

	/**
	 * An action is what a manifest's `on_enter`, `on_collect`, `on_win`... lists run:
	 * `{ "do": "add_score", "value": 10 }` calls `fn(game, { value: 10 }, context)`,
	 * where `context` is `{ entity, other }` (either may be null).
	 */
	registerAction(name, fn) {
		if (!name || typeof fn !== 'function') throw new Error('registerAction: needs a name and a function');
		this.actions.set(name, fn);
		return fn;
	}

	/** A copy, so one game's script registrations never leak into another game on the same page. */
	clone() {
		const copy = new Registry();
		for (const [key, value] of this.components) copy.components.set(key, value);
		for (const [key, value] of this.systems) copy.systems.set(key, value);
		for (const [key, value] of this.actions) copy.actions.set(key, value);
		return copy;
	}
}

/** The registry every `install` fills. A Game takes a clone of it unless given its own. */
export const defaultRegistry = new Registry();
