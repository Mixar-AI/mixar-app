// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { System } from '../core/system.js';
import { pageClient } from './client.js';

/**
 * Lets Mixar playtest the game it is previewing (docs/modules/game-engine.md,
 * section 7). On any page but a loopback one opened with `?mxbridge=...` it
 * has no client, adds no listener and does nothing.
 */
export class DevBridge extends System {
	static id = 'dev_bridge';
	static order = 990;
	static headless = false;
	static runsWhenPaused = true;

	constructor(game) {
		super(game);
		this.client = pageClient();
		if (this.client) this.client.attach(game);
	}

	dispose() {
		if (this.client) this.client.detach(this.game);
	}
}

export function install(registry) {
	registry.registerSystem(DevBridge);
	// From here on, not from the first game: a page that never gets as far as a game must be able to say why.
	pageClient();
}
