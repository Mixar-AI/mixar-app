// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { System } from '../core/system.js';
import { DEFAULT_BINDINGS, normaliseBindings, readBindings } from './bindings.js';
import { Devices } from './devices.js';
import { Pointer } from './pointer.js';
import { Reticle } from './reticle.js';
import { TouchControls } from './touch.js';

/** How fast the view turns with a stick held right over, in radians a second. `look_x` of 1 means this. */
export const LOOK_RATE = 2.6;
/** Radians of turn per pixel of mouse movement. */
const MOUSE_LOOK = 0.0023;
const DOWN = 0.5;

/** These keep working while the player is held (a race countdown). */
const NEVER_HELD = new Set(['pause', 'camera', 'look_x', 'look_y', 'menu_ok', 'menu_back', 'menu_up', 'menu_down', 'menu_left', 'menu_right']);
/** What the held player's controls read as, where that isn't 0. */
const HELD_VALUES = { handbrake: 1 };

const NOTHING = new Set();

/**
 * Every control in the game, by action name. Devices are sampled once per
 * fixed step, so `pressed` is true for exactly one step however the frames
 * fall; a tap shorter than a step still counts. In a frame hook (`update`,
 * `lateUpdate`) `pressed` covers the steps since the last frame instead, so a
 * script that reads it there neither misses a press nor sees it twice.
 */
export class InputSystem extends System {
	static id = 'input';
	static order = 10;
	static runsWhenPaused = true;

	constructor(game) {
		super(game);
		/** Codes held now, and codes that went down since the last sample. */
		this.keys = new Set();
		this.tapped = new Set();
		/** Analogue values from the touch controls, on a par with keys and sticks. */
		this.touch = new Map();
		this.devices = null;
		this.controls = null;
		this.pointerState = new Pointer();
		this.reticle = null;
		/** Called when the browser takes the pointer lock back (the player pressed Escape). The ui pauses on it. */
		this.onPointerLost = null;

		this._actions = new Map();
		this._virtual = new Map();
		this._consumed = new Set();
		/** Actions to press for one step: what a tap on the view does. */
		this._taps = new Set();
		this._held = false;
		this._pad = null;
		this._padFrame = -1;
		this._inFrame = false;
		this._step = { pressed: NOTHING, released: NOTHING };
		this._frame = { pressed: NOTHING, released: NOTHING };
		this._sinceFrame = { pressed: new Set(), released: new Set() };
		this._look = { step: [0, 0], frame: [0, 0] };
		this._lookValue = { step: [0, 0], frame: [0, 0] };
		this._zoom = 0;

		for (const [name, spec] of Object.entries(DEFAULT_BINDINGS)) this.bind(name, spec);
		const settings = (game.manifest && game.manifest.input) || {};
		/** `"pointer": "aim"`: the mouse points at things and is never captured, a tap fires, and nothing the player points with turns the view. */
		this.aiming = settings.pointer === 'aim';
		for (const [name, spec] of Object.entries(settings.actions || {})) if (spec) this.bind(name, spec);
	}

	init() {
		this._stop = this.game.on('state', ({ state }) => {
			if (state === 'playing') this._absorb();
		});
		if (this.game.headless || typeof document === 'undefined') return;
		this.devices = new Devices(this);
		if (this.aiming) this.reticle = new Reticle(this);
	}

	/** The touch controls depend on what the player is, so they wait for the entities. */
	ready() {
		if (this.devices) this.controls = new TouchControls(this);
	}

	// --- What the game reads
	/** An action's value: 0..1 for a button or a pedal, -1..1 for a two-way axis. `look_*` can pass 1 with a mouse. */
	axis(name) {
		if (this._held && !NEVER_HELD.has(name)) return HELD_VALUES[name] || 0;
		if (this._consumed.has(name)) return 0;
		const action = this._actions.get(name);
		let value = action ? action.value : this._virtualValue(name) || 0;
		if ((name === 'look_x' || name === 'look_y') && !this._virtual.has(name)) {
			value += this._lookValue[this._inFrame ? 'frame' : 'step'][name === 'look_x' ? 0 : 1];
		}
		return value;
	}

	down(name) {
		return Math.abs(this.axis(name)) > DOWN;
	}

	/** Went down in this fixed step (in a frame hook: since the last frame). */
	pressed(name) {
		return this._edge('pressed', name);
	}

	released(name) {
		return this._edge('released', name);
	}

	/**
	 * Where the player points: `{ x, y, inside }`, x right and y up, -1..1 from edge to edge. `inside` is false until something
	 * has pointed at the view; a captured mouse is in the middle. `game.camera.pick()` says what is there.
	 */
	get pointer() {
		return this.pointerState.read(!!(this.devices && this.devices.locked));
	}

	// --- What drives it
	/** Point from code; it wins over every device until given `null`. */
	setPointer(x, y) {
		this.pointerState.set(x, y);
	}

	/** Press an action for one fixed step. */
	tap(name) {
		this._taps.add(name);
	}

	/** Drive an action from code; it wins over every device until given `null`. Touch, AI and playtests use it. */
	setVirtual(name, value) {
		if (value === null || value === undefined) this._virtual.delete(name);
		else this._virtual.set(name, typeof value === 'boolean' ? Number(value) : Number(value) || 0);
		if (!this._actions.has(name)) this.bind(name, []);
	}

	/** Replace an action's bindings, or make a new action: one binding or a list (see bindings.js). */
	bind(name, spec) {
		const before = this._actions.get(name);
		this._actions.set(name, { bindings: normaliseBindings(spec), value: before ? before.value : 0, wasDown: before ? before.wasDown : false });
		this._bound = null;
	}

	/** Hold the player still: every gameplay action reads 0, the handbrake 1. The pause, camera and look actions still work. */
	hold(on) {
		this._held = !!on;
	}

	get held() {
		return this._held;
	}

	/** This press has been dealt with: the action reads as up until the player lets go. */
	consume(name) {
		this._consumed.add(name);
	}

	/** Pixels the pointer moved while it turns the view: right and down are positive. */
	addLook(dx, dy) {
		for (const part of [this._look.step, this._look.frame]) {
			part[0] += dx;
			part[1] -= dy;
		}
	}

	addZoom(amount) {
		this._zoom += amount;
	}

	/** Wheel movement since the last call, for the camera: positive is away. */
	takeZoom() {
		const zoom = this._zoom;
		this._zoom = 0;
		return zoom;
	}

	/**
	 * `lock`: a click on the game captures the mouse (third and first person). `drag`: the view turns while a button is held.
	 * The camera chooses between them; a game that aims is always `aim`, whatever the camera.
	 */
	get pointerMode() {
		return this.aiming ? 'aim' : this._pointerMode || 'drag';
	}
	set pointerMode(mode) {
		this._pointerMode = mode;
		if (this.pointerMode !== 'lock') this.releasePointer();
	}

	/** Capture the mouse if this camera wants it. Browsers allow it only from a click or a key. */
	capturePointer() {
		if (this.pointerMode === 'lock' && this.devices) this.devices.lock();
	}

	releasePointer() {
		if (this.devices) this.devices.unlock();
	}

	/** The keys of an action, one list per binding, for a controls hint: `[{ keys: ['KeyA', 'ArrowLeft'], scale: 1 }, ...]`. */
	keysOf(name) {
		const action = this._actions.get(name);
		return action ? action.bindings.filter((binding) => binding.keys.length).map(({ keys, scale }) => ({ keys: [...keys], scale })) : [];
	}

	/** Whether any action listens to this key code. */
	isBound(code) {
		if (!this._bound) {
			this._bound = new Set();
			for (const action of this._actions.values()) for (const binding of action.bindings) for (const key of binding.keys) this._bound.add(key);
		}
		return this._bound.has(code);
	}

	press(code) {
		this.keys.add(code);
		this.tapped.add(code);
	}

	release(code) {
		this.keys.delete(code);
	}

	/** Let go of everything: the window lost focus, so no key-up will come. */
	releaseAll() {
		this.keys.clear();
		this.tapped.clear();
		this.touch.clear();
		this._taps.clear();
	}

	// --- The loop
	fixedUpdate(dt) {
		this._inFrame = false;
		this._step = this._sample();
		for (const name of this._step.pressed) this._sinceFrame.pressed.add(name);
		for (const name of this._step.released) this._sinceFrame.released.add(name);
		this._takeLook('step', dt);
		if (this.aiming) this._aim(dt);
	}

	update(dt) {
		// No fixed steps while a menu is up: the frame samples the devices itself.
		if (this.game.state === 'playing') this._frame = this._sinceFrame;
		else this._frame = this._sample();
		this._sinceFrame = { pressed: new Set(), released: new Set() };
		this._takeLook('frame', dt);
		this._inFrame = true;
		if (this.controls) this.controls.update();
		if (this.reticle) this.reticle.update();
	}

	snapshot() {
		const active = {};
		for (const name of this._actions.keys()) {
			const value = this.axis(name);
			if (value && !name.startsWith('menu_')) active[name] = Math.round(value * 100) / 100;
		}
		const snap = { active, held: this._held };
		const { x, y, inside } = this.pointer;
		if (this.aiming || this.pointerState.own) snap.pointer = { x: Math.round(x * 1000) / 1000, y: Math.round(y * 1000) / 1000, inside };
		return snap;
	}

	dispose() {
		if (this._stop) this._stop();
		if (this.controls) this.controls.dispose();
		if (this.reticle) this.reticle.dispose();
		if (this.devices) this.devices.dispose();
		this.releaseAll();
	}

	// --- Internals
	_edge(kind, name) {
		if (this._held && !NEVER_HELD.has(name)) return false;
		if (this._consumed.has(name)) return false;
		return (this._inFrame ? this._frame : this._step)[kind].has(name);
	}

	_virtualValue(name) {
		return this._virtual.has(name) ? this._virtual.get(name) : null;
	}

	/** Read every action once and work out what changed since the last time. */
	_sample() {
		const { keys, tapped } = this;
		const seen = tapped.size ? { has: (code) => keys.has(code) || tapped.has(code) } : keys;
		const pad = this._gamepad();
		const pressed = new Set();
		const released = new Set();
		for (const [name, action] of this._actions) {
			const virtual = this._virtualValue(name);
			let value = virtual;
			let again = false;
			if (virtual === null) {
				value = readBindings(action.bindings, seen, pad);
				const touch = this.touch.get(name);
				if (touch && Math.abs(touch) > Math.abs(value)) value = touch;
				// Let go and pressed again between two samples is still a new press.
				again = tapped.size > 0 && action.bindings.some((binding) => binding.keys.some((code) => tapped.has(code)));
				if (this._taps.has(name)) {
					value = 1;
					again = true;
				}
			}
			const down = Math.abs(value) > DOWN;
			if (down && (!action.wasDown || again)) pressed.add(name);
			if (!down) {
				if (action.wasDown) released.add(name);
				this._consumed.delete(name);
			}
			action.value = value;
			action.wasDown = down;
		}
		tapped.clear();
		this._taps.clear();
		return { pressed, released };
	}

	/** What turns the view in other games points in this one. */
	_aim(dt) {
		const x = this.axis('look_x');
		const y = this.axis('look_y');
		if (x || y) this.pointerState.push(x, y, dt, this.devices ? this.devices.aspect : 1);
	}

	/** Play starts or resumes: what is already down stays down, but the press that closed the menu is not a jump. */
	_absorb() {
		this._sample();
		this._step = this._frame = { pressed: NOTHING, released: NOTHING };
		this._sinceFrame = { pressed: new Set(), released: new Set() };
		this._look.step = [0, 0];
		this._look.frame = [0, 0];
	}

	_takeLook(kind, dt) {
		if (!(dt > 0)) {
			this._lookValue[kind] = [0, 0];
			return;
		}
		const scale = MOUSE_LOOK / (LOOK_RATE * dt);
		this._lookValue[kind] = this._look[kind].map((pixels) => pixels * scale);
		this._look[kind] = [0, 0];
	}

	_gamepad() {
		if (!this.devices) return null;
		// Asking the browser is not free: once a frame is enough.
		if (this._padFrame !== this.game.time.frame) {
			this._padFrame = this.game.time.frame;
			this._pad = this.devices.gamepad();
		}
		return this._pad;
	}
}
