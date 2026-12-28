// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { el, styleSheet } from '../ui/dom.js';

const CSS = `
.mx-reticle { position: absolute; z-index: 3; width: 26px; height: 26px; margin: -13px 0 0 -13px; pointer-events: none; border: 2px solid #fff; border-radius: 50%;
	box-shadow: 0 0 0 1px rgb(0 0 0 / .55), inset 0 0 0 1px rgb(0 0 0 / .55); }
.mx-reticle::after { content: ''; position: absolute; left: 50%; top: 50%; width: 4px; height: 4px; margin: -2px 0 0 -2px; border-radius: 50%; background: #fff; box-shadow: 0 0 0 1px rgb(0 0 0 / .55); }
.mx-reticle[hidden] { display: none; }
`;

/**
 * The crosshair of a game that aims. The mouse has the browser's own, which
 * nothing on the page can move: so when a stick or code points instead, this
 * one is drawn there and the mouse's is hidden.
 */
export class Reticle {
	constructor(input) {
		this.input = input;
		this.canvas = input.devices.canvas;
		this.node = null;
		this._cursor('crosshair');
	}

	update() {
		const { input } = this;
		const { own, by } = input.pointerState;
		const drawn = input.game.state === 'playing' && (!!own || by === 'stick');
		this._cursor(drawn ? 'none' : 'crosshair');
		if (drawn && !this.node) this._build();
		if (!this.node) return;
		this.node.hidden = !drawn;
		if (!drawn) return;
		const { x, y } = input.pointer;
		this.node.style.left = `${(x + 1) * 50}%`;
		this.node.style.top = `${(1 - y) * 50}%`;
	}

	dispose() {
		this._cursor('');
		if (this.node) this.node.remove();
		this.node = null;
	}

	_build() {
		const { container } = this.input.game.platform;
		if (!container) return;
		this.node = el('div', 'mx-reticle');
		this.node.append(styleSheet(CSS));
		container.append(this.node);
	}

	/** The canvas outlives the game: a restart plays another one on it. */
	_cursor(name) {
		if (!this.canvas || !this.canvas.style || this._shown === name) return;
		this._shown = name;
		this.canvas.style.cursor = name;
	}
}
