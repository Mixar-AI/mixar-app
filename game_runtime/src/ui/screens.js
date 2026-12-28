// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { el } from './dom.js';
import { MenuModel } from './flow.js';
import { keyList } from './hud.js';

const STEPS = 10;
/** A heading longer than this gets the smaller size. */
const LONG = 22;

/**
 * One full-screen menu: a heading, some lines, and items of which exactly one
 * is lit, whether the mouse, the keys or a gamepad lit it.
 * `onChoose(item)` runs an item; `onLevel(name, level)` hears a slider.
 */
export class Screen {
	constructor(root, content, { still = false, touch = false, onChoose, onLevel }) {
		this.content = content;
		this.menu = new MenuModel(content.items);
		this.onChoose = onChoose;
		this.onLevel = onLevel;
		/** A key's own press can come back as a click on the lit button: one press, one choice. */
		this._chosenAt = -Infinity;

		const node = (this.node = el('div', still ? 'mx-screen mx-stop' : 'mx-screen'));
		node.setAttribute('role', 'dialog');
		node.setAttribute('aria-label', content.heading || 'Menu');
		if (content.heading) node.append(el('h1', content.heading.length > LONG ? 'mx-long' : '', content.heading));
		if (content.text) node.append(el('p', '', content.text));
		if (content.rows.length) {
			const rows = el('dl', 'mx-rows');
			for (const { label, value } of content.rows) rows.append(el('dt', '', label), el('dd', '', value));
			node.append(rows);
		}
		const menu = el('div', 'mx-menu');
		this.buttons = content.items.map((item, index) => this._item(item, index));
		menu.append(...this.buttons);
		node.append(menu);
		if (content.controls.length && !touch) node.append(keyList(content.controls));
		if (content.anywhere) node.addEventListener('click', (event) => {
			if (event.target.closest('button')) return;
			this.choose(content.items.find((item) => item.act === content.anywhere));
		});
		root.append(node);
		this._light(0);
	}

	/** A key press while this screen is up. Returns whether it was used. */
	key(code) {
		switch (code) {
			case 'ArrowUp':
			case 'KeyW':
				this.move(-1);
				return true;
			case 'ArrowDown':
			case 'KeyS':
				this.move(1);
				return true;
			case 'ArrowLeft':
			case 'KeyA':
				this.adjust(-1);
				return true;
			case 'ArrowRight':
			case 'KeyD':
				this.adjust(1);
				return true;
			case 'Enter':
			case 'NumpadEnter':
			case 'Space':
				this.choose();
				return true;
			default:
				return false;
		}
	}

	move(by) {
		this._light(this.menu.move(by));
	}

	adjust(by) {
		const { item, index } = this.menu;
		if (this.menu.adjust(by) !== null) this._level(item, index);
	}

	choose(item = this.menu.item) {
		const now = performance.now();
		if (!item || item.slider !== undefined || now - this._chosenAt < 400) return;
		this._chosenAt = now;
		this.onChoose(item);
	}

	remove() {
		this.node.remove();
	}

	// --- Internals
	_item(item, index) {
		const button = el('button', 'mx-item', item.label);
		button.type = 'button';
		button.addEventListener('pointermove', () => {
			if (this.menu.index !== index) this._light((this.menu.index = index));
		});
		button.addEventListener('focus', () => {
			if (this.menu.index !== index) this._light((this.menu.index = index));
		});
		if (item.slider === undefined) {
			button.addEventListener('click', () => this.choose(item));
			return button;
		}
		const level = el('span', 'mx-level');
		for (let i = 0; i < STEPS; i++) level.append(el('i'));
		button.append(level);
		button.setAttribute('role', 'slider');
		button.setAttribute('aria-valuemin', '0');
		button.setAttribute('aria-valuemax', '10');
		const drag = (event) => {
			const box = level.getBoundingClientRect();
			this.menu.index = index;
			// The far left of the bar is off; a touch on the first step is one step.
			this.menu.setLevel(Math.ceil(((event.clientX - box.left) / box.width) * STEPS) / STEPS);
			this._level(item, index);
		};
		level.addEventListener('pointerdown', (event) => {
			level.setPointerCapture(event.pointerId);
			drag(event);
		});
		level.addEventListener('pointermove', (event) => {
			if (event.buttons) drag(event);
		});
		this._fill(button, item);
		return button;
	}

	_level(item, index) {
		this._fill(this.buttons[index], item);
		this.onLevel(item.slider, item.value);
	}

	_fill(button, item) {
		const full = Math.round(item.value * STEPS);
		[...button.querySelectorAll('i')].forEach((step, i) => step.classList.toggle('mx-full', i < full));
		button.setAttribute('aria-valuenow', String(full));
	}

	_light(index) {
		this.buttons.forEach((button, i) => button.classList.toggle('mx-lit', i === index));
		this.buttons[index]?.focus({ preventScroll: true });
	}
}
