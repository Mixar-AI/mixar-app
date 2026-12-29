// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { Component } from '../core/component.js';

/**
 * How much an entity can take. The player's is kept in the var `health`,
 * which the HUD shows; another entity's is written to a var only if it names
 * one of its own.
 */
export class Health extends Component {
	static type = 'health';
	static defaults = { max: 3, var: 'health', on_zero: [{ do: 'lose' }] };

	init() {
		this.max = Number(this.props.max) || 1;
		this.value = this.max;
		this._write();
	}

	damage(amount, by = null) {
		if (!(amount > 0) || this.value <= 0 || this.game.state !== 'playing') return;
		this.value = Math.max(0, this.value - amount);
		this._write();
		if (this.value === 0) this._zero(by);
	}

	heal(amount) {
		if (!(amount > 0) || this.value <= 0) return;
		this.value = Math.min(this.max, this.value + amount);
		this._write();
	}

	refill() {
		this.value = this.max;
		this._write();
	}

	snapshot() {
		return { value: this.value, max: this.max };
	}

	get isPlayers() {
		return this.entity === this.game.player;
	}

	_write() {
		if (this.isPlayers || this.props.var !== Health.defaults.var) this.game.vars.set(this.props.var, this.value);
	}

	_zero(by) {
		const { game, entity, props } = this;
		if (this.isPlayers && game.rules && game.rules.lives > 0) {
			// With lives, an empty bar costs one. The last one loses the game.
			if (game.rules.loseLife(entity)) this.refill();
			return;
		}
		// An enemy left on the default must not end the player's game.
		if (!this.isPlayers && props.on_zero === Health.defaults.on_zero) game.destroy(entity);
		else game.runActions(props.on_zero, { entity, other: by || entity });
	}
}
