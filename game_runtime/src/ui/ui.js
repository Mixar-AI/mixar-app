// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { System } from '../core/system.js';
import { applyTheme, el, styleSheet } from './dom.js';
import { END_DELAY, screenContent, screenFor, shouldPause } from './flow.js';
import { controlsOf, formatTime, resultsOf } from './format.js';
import { Hud } from './hud.js';
import { Screen } from './screens.js';
import { remember } from './store.js';
import { UI_CSS } from './styles.js';

/** Escape both gives the mouse back and, in some browsers, arrives as a key: it must not pause and resume at once. */
const SETTLE_MS = 250;

/** The overlay on the game: the HUD, the title, pause and end screens, messages. */
export class UiSystem extends System {
	static id = 'ui';
	static order = 950;
	static headless = false;
	static runsWhenPaused = true;

	constructor(game) {
		super(game);
		this.root = null;
		this.hud = null;
		/** The name of the screen that is up, or null. */
		this.screen = null;
		/** Whether the game stops by itself when the window or the mouse is taken away. A playtest runs in a window nobody looks at. */
		this.autoPause = !(typeof location !== 'undefined' && /[?&]mxbridge=/.test(location.search));
		this._view = null;
		this._due = null;
		this._ownPause = false;
		this._pausedAt = -Infinity;
		this._stops = [];
		this._abort = null;
	}

	init() {
		const { game } = this;
		const { container } = game.platform;
		if (!container || typeof document === 'undefined') return;
		this.root = el('div', 'mx-ui');
		this.root.append(styleSheet(UI_CSS));
		applyTheme(this.root, game.manifest.theme);
		container.append(this.root);

		this._abort = new AbortController();
		const { signal } = this._abort;
		window.addEventListener('keydown', (event) => this._key(event), { signal });
		window.addEventListener('blur', () => this._pause('blur'), { signal });
		document.addEventListener('visibilitychange', () => {
			if (document.hidden) this._pause('blur');
		}, { signal });
		if (game.input) game.input.onPointerLost = () => this._pause('pointer');

		this._stops.push(
			game.on('state', (event) => this._stateChanged(event)),
			game.on('message', ({ text, seconds }) => this.message(text, seconds)),
			game.on('lap', (event) => this._lap(event)),
			game.on('var_changed', ({ name, value, previous }) => {
				if ((name === 'health' || name === 'lives') && previous !== undefined && value < previous) this.hud?.hurt();
			}),
		);
	}

	ready() {
		if (this.root) this.hud = new Hud(this.root, this.game);
	}

	// --- For the game and its scripts
	/** A line across the top of the view. An empty text takes it away. */
	message(text, seconds = 3) {
		this.hud?.message(text === null || text === undefined ? '' : String(text), Number(seconds) || 3);
	}

	/** Turn a built-in widget on or off (`speed`, `timer`, `score`...), or show a value of the game's own under any other key; null removes it. */
	setHud(key, value) {
		this.hud?.set(key, value);
	}

	/**
	 * Put up a screen: "title", "pause", "win", "lose", or the game's own under any name with
	 * `{ title, text, rows: [{ label, value }], buttons: [{ label, actions }], pause: true }`.
	 */
	showScreen(name, info = {}) {
		if (!this.root) return;
		const { game } = this;
		const own = !['title', 'pause', 'win', 'lose'].includes(name);
		// The game waits while its own screen is up, unless it says otherwise.
		if (own && info.pause !== false && game.state === 'playing') {
			this._ownPause = true;
			game.pause();
		}
		this._take();
		this.screen = name;
		this.hud?.settle();
		const volume = game.audio ? game.audio.volume : null;
		const content = screenContent(name, { manifest: game.manifest, info, results: resultsOf(game), volume, controls: controlsOf(game) });
		this._view = new Screen(this.root, content, {
			still: name === 'pause' || own,
			touch: !!game.input?.controls?.root,
			onChoose: (item) => this._choose(item),
			onLevel: (_name, level) => {
				game.audio?.setVolume(level);
				game.audio?.play('click');
				remember(game, 'volume', level);
			},
		});
		game.input?.releasePointer?.();
	}

	hideScreen() {
		this._take();
		if (this._ownPause) {
			this._ownPause = false;
			this.game.resume();
		}
	}

	// --- The loop
	fixedUpdate() {
		if (this.game.input?.pressed('pause')) this._pause('button');
	}

	update(dt) {
		if (!this.root) return;
		const { game } = this;
		// The shell starts a game that has no title screen; this is for a page that does not.
		if (game.state === 'ready' && !this.screen && game.time.frame > 1) game.start();
		if (this._due && (this._due.left -= dt) <= 0) {
			const { name, info } = this._due;
			this._due = null;
			this.showScreen(name, info);
		}
		const touch = game.input?.controls;
		this.root.classList.toggle('mx-touching', !!touch?.root);
		this.root.classList.toggle('mx-pads', !!touch?.pads); // thumbs along the bottom, so the hint moves up
		if (this._view) this._menu();
	}

	/** After the camera, so that the marker sits on what it marks. */
	lateUpdate(dt) {
		this.hud?.update(dt);
	}

	snapshot() {
		return { screen: this.screen };
	}

	dispose() {
		if (this._abort) this._abort.abort();
		for (const stop of this._stops) stop();
		if (this.game.input) this.game.input.onPointerLost = null;
		this._take();
		if (this.root) this.root.remove();
		this.root = this.hud = null;
	}

	// --- Internals
	_stateChanged({ state, ...info }) {
		this._due = null;
		const name = screenFor(state, this.game.manifest.screens);
		if (state === 'playing') {
			this._ownPause = false;
			this._take();
			this.game.input?.capturePointer?.();
			return;
		}
		if (state === 'won' || state === 'lost') this.game.input?.releasePointer?.();
		this.hud?.settle();
		if (!name || (state === 'paused' && this._ownPause)) return;
		// The end is worth seeing before the menu covers it.
		if (name === 'win' || name === 'lose') this._due = { name, info, left: END_DELAY };
		else this.showScreen(name, info);
	}

	_pause(reason) {
		const { game } = this;
		if (!this.root || !shouldPause(reason, { state: game.state, screens: game.manifest.screens, autoPause: this.autoPause })) return;
		this._pausedAt = performance.now();
		game.pause();
	}

	/** What a gamepad, and the pause key, do in a menu. The keyboard comes through `_key`. */
	_menu() {
		const { input } = this.game;
		const view = this._view;
		if (!input) return;
		if (this.screen === 'pause' && performance.now() - this._pausedAt > SETTLE_MS && (input.pressed('pause') || input.pressed('menu_back'))) {
			this.game.resume();
			return;
		}
		if (input.pressed('menu_up')) view.move(-1);
		if (input.pressed('menu_down')) view.move(1);
		if (input.pressed('menu_left')) view.adjust(-1);
		if (input.pressed('menu_right')) view.adjust(1);
		if (input.pressed('menu_ok')) view.choose();
	}

	_key(event) {
		if (!this._view || event.metaKey || event.ctrlKey || event.altKey) return;
		if (event.repeat ? /^(Enter|NumpadEnter|Space)$/.test(event.code) : this._view.key(event.code)) event.preventDefault();
	}

	_choose(item) {
		const { game } = this;
		game.audio?.play('click');
		switch (item.act) {
			case 'start':
				game.start();
				break;
			case 'resume':
				game.resume();
				break;
			case 'restart':
				game.restart();
				break;
			default:
				// First the game goes on, so that a button can win it or open the next screen.
				this.hideScreen();
				game.runActions(item.actions, { entity: game.player, other: game.player });
		}
	}

	_lap({ lap, time, best }) {
		if (this.game.state !== 'playing' || !(this.game.rules?.course?.lapTimes.length)) return;
		this.message(`Lap ${lap}: ${formatTime(time)}${lap > 1 && time === best ? ', your best' : ''}`, 3);
	}

	_take() {
		if (this._view) this._view.remove();
		this._view = null;
		this.screen = null;
		this.hud?.settle();
	}
}
