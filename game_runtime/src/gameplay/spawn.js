// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { Component } from '../core/component.js';

/** Where an entity starts and comes back to: the rules move it here when play begins. */
export class Spawn extends Component {
	static type = 'spawn';
	static defaults = { for: 'player' };

	/** Whether this is the start of `entity`. */
	isFor(entity) {
		const name = this.props.for || 'player';
		return entity.id === name || entity.hasTag(name) || (name === 'player' && entity === this.game.player);
	}
}
