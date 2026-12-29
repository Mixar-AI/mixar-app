// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Which screen is up and what it offers, as plain logic: no DOM here.

/** The screen a game state asks for, given the manifest's `screens`. Null is none. */
export function screenFor(state, screens = {}) {
	switch (state) {
		case 'ready':
			return screens.title ? 'title' : null;
		case 'paused':
			return screens.pause ? 'pause' : null;
		case 'won':
			return screens.win === false ? null : 'win';
		case 'lost':
			return screens.lose === false ? null : 'lose';
		default:
			return null;
	}
}

/**
 * Whether the HUD is out of sight. Every screen is see-through, so while one is
 * up nothing of the HUD may stay behind it: no controls, no message, no score.
 */
export const hudHidden = (state, screen) => state === 'ready' || !!screen;

/** Seconds the finish stays in view before its screen comes up. */
export const END_DELAY = 0.9;

/**
 * What a screen says and offers. An item does one thing: `act` is a word the
 * ui system knows, `actions` a manifest action list; `slider` is a level of 0..1.
 */
export function screenContent(name, { manifest, info = {}, results = [], volume = null, controls = [] }) {
	const own = (manifest.screens && typeof manifest.screens[name] === 'object' && manifest.screens[name]) || {};
	switch (name) {
		case 'title':
			return { heading: manifest.title || 'Game', text: manifest.description || '', items: [{ label: 'Start', act: 'start' }], rows: [], controls, anywhere: 'start' };
		case 'pause': {
			const items = [{ label: 'Resume', act: 'resume' }, { label: 'Restart', act: 'restart' }];
			if (volume !== null) items.push({ label: 'Volume', slider: 'volume', value: volume });
			return { heading: 'Paused', text: '', items, rows: [], controls };
		}
		case 'win':
			return { heading: own.title || info.message || 'You win', text: own.message || (own.title && info.message) || '', items: [{ label: 'Play again', act: 'restart' }], rows: results, controls: [] };
		case 'lose':
			return { heading: own.title || info.message || 'Game over', text: own.message || (own.title && info.message) || '', items: [{ label: 'Play again', act: 'restart' }], rows: results, controls: [] };
		default: {
			// A game's own screen: ui.showScreen('shop', { title, text, buttons: [{ label, actions }], rows }).
			const buttons = Array.isArray(info.buttons) && info.buttons.length ? info.buttons : [{ label: 'Continue' }];
			return {
				heading: info.title || '',
				text: info.text || info.message || '',
				items: buttons.map((button) => ({ label: String(button.label || 'OK'), act: 'close', actions: button.actions || [] })),
				rows: info.rows || [],
				controls: [],
			};
		}
	}
}

/** The lit item of a menu, for keys, a gamepad and the mouse alike. */
export class MenuModel {
	constructor(items) {
		this.items = items;
		this.index = 0;
	}
	get item() {
		return this.items[this.index] || null;
	}
	move(by) {
		if (this.items.length) this.index = (this.index + by + this.items.length) % this.items.length;
		return this.index;
	}
	/** Left and right move a slider by a tenth. Returns the new level, or null when the lit item isn't one. */
	adjust(by) {
		const { item } = this;
		if (!item || item.slider === undefined) return null;
		return this.setLevel(Math.round(item.value * 10) / 10 + by * 0.1);
	}
	setLevel(level) {
		this.item.value = Math.round(Math.min(1, Math.max(0, level)) * 10) / 10;
		return this.item.value;
	}
}

/** Whether a game that is being played should stop, and why. `reason`: button | blur | pointer. */
export function shouldPause(reason, { state, screens = {}, autoPause = true }) {
	if (state !== 'playing' || !screens.pause) return false;
	return reason === 'button' || autoPause;
}
