// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { redlineOf } from '../audio/engine.js';
import { el } from './dom.js';
import { hudHidden } from './flow.js';
import { controlsOf, formatGear, formatSpeed, formatTime, formatTimeLeft, formatValue, hudPlan, labelOf } from './format.js';
import { Waypoint } from './waypoint.js';

/** Seconds the controls stay up once the player can move. */
const HINT_FOR = 7;
const MOST_PIPS = 10;
const BUILT_IN = ['speed', 'timer', 'lap', 'score', 'health', 'lives', 'waypoint', 'hint', 'left'];

/** Change an element's text only when it differs: this runs every frame. */
const say = (node, text) => {
	if (node.textContent !== text) node.textContent = text;
};
const show = (node, on) => {
	if (node.hidden === on) node.hidden = !on;
};

/** `Score 12`: a label and a value side by side. */
function stat(parent, label) {
	const node = el('div', 'mx-stat');
	const name = el('span', '', label);
	const value = el('b');
	node.append(name, value);
	node.hidden = true;
	parent.append(node);
	return { node, name, value };
}

/** Everything on the screen while the game is played. Reads the game each frame; keeps nothing of its own. */
export class Hud {
	constructor(root, game) {
		this.game = game;
		this.root = root;
		this.settings = { ...(game.manifest.hud || {}) };
		this.node = el('div', 'mx-hud');
		root.append(this.node);
		this._build();
		this.custom = new Map();
		this._count = null;
		this._goFor = 0;
		this._hintFor = HINT_FOR;
		this._messageFor = 0;
		this._leftAt = -1;
		this._left = 0;
		this.replan();
		this.settle();
	}

	/** Work out the widgets again: the settings or the player changed. */
	replan() {
		const { game } = this;
		const { player, rules } = game;
		const props = rules ? rules.props : {};
		this.plan = hudPlan(this.settings, {
			vehicle: !!player && player.has('vehicle'),
			health: !!player && player.has('health'),
			mode: rules ? rules.mode : 'free',
			lives: props.lives || 0,
			timeLimit: props.time_limit || 0,
			target: props.target_score || 0,
			scoreVar: props.var,
			laps: rules && rules.course ? rules.course.laps : 0,
		});
		if (this.plan.score) say(this.score.name, this.plan.score.label);
		for (const { node } of this.vars) node.remove();
		this.vars = this.plan.vars.map(({ name, label }) => ({ ...stat(this.right, label), key: name }));
		this._fillHint();
	}

	/** `ui.setHud`: turn a built-in widget on or off, or show a line of the game's own. */
	set(key, value) {
		if (BUILT_IN.includes(key)) {
			this.settings[key] = value;
			this.replan();
			return;
		}
		let line = this.custom.get(key);
		if (value === null || value === undefined || value === false) {
			if (line) line.node.remove();
			this.custom.delete(key);
			return;
		}
		if (!line) this.custom.set(key, (line = stat(this.right, labelOf(key))));
		const own = typeof value === 'object';
		if (own && value.label !== undefined) say(line.name, String(value.label));
		say(line.value, formatValue(own ? value.value : value));
		line.node.hidden = false;
	}

	message(text, seconds = 3) {
		this.line.textContent = text;
		this.line.classList.toggle('mx-on', !!text);
		this._messageFor = text ? seconds : 0;
	}

	hurt() {
		this.flash.classList.remove('mx-on');
		void this.flash.offsetWidth; // start the animation over
		this.flash.classList.add('mx-on');
	}

	/**
	 * Out of the way of a screen, in the same moment the screen comes up: a screen
	 * is see-through, and there may be no next frame to do it in (a playtest that
	 * holds the game, a page in the background).
	 */
	settle() {
		const { state, ui } = this.game;
		this.node.classList.toggle('mx-dim', hudHidden(state, ui && ui.screen));
		// How to play is of no use once the game is over, with an end screen or without.
		if (state === 'won' || state === 'lost') this.hint.classList.add('mx-gone');
	}

	update(dt) {
		const { game, plan } = this;
		const { player, rules, vars, state } = game;
		this.settle();
		if (this._messageFor > 0 && state !== 'paused' && (this._messageFor -= dt) <= 0) this.line.classList.remove('mx-on');
		this._speed(player && player.get('vehicle'));
		this._clock(rules);
		if (plan.score) {
			const { value } = this.score;
			const score = vars.get(plan.score.var);
			show(this.score.node, !plan.score.auto || !!score);
			say(value, plan.score.target ? `${formatValue(score)}/${formatValue(plan.score.target)}` : formatValue(score));
		} else show(this.score.node, false);
		this._remaining(rules);
		show(this.lives.node, plan.lives);
		if (plan.lives) say(this.lives.value, formatValue(vars.get('lives')));
		this._health(player && player.get('health'));
		for (const { node, value, key } of this.vars) {
			show(node, vars.has(key));
			say(value, formatValue(vars.get(key)));
		}
		this._countdown(rules, dt);
		if (state === 'playing' && !(rules && rules.countdown !== null) && this._hintFor > 0 && (this._hintFor -= dt) <= 0) this.hint.classList.add('mx-gone');
		this.waypoint.update(plan.waypoint && state === 'playing' && rules && rules.countdown === null ? rules.waypoint : null, player, game.camera && game.camera.active);
	}

	// --- Internals
	_build() {
		this.left = el('div', 'mx-tl');
		this.right = el('div', 'mx-tr');
		const corner = el('div', 'mx-br');
		this.clock = el('div', 'mx-clock');
		this.left.append(this.clock);
		this.lap = stat(this.left, 'Lap');
		this.best = stat(this.left, 'Best');
		this.score = stat(this.right, 'Score');
		this.remaining = stat(this.right, 'Left');
		this.lives = stat(this.right, 'Lives');
		this.health = stat(this.right, 'Health');
		this.vars = [];

		this.speed = el('div', 'mx-speed');
		this.gear = el('em');
		this.number = el('span');
		this.unit = el('small');
		this.speed.append(this.gear, this.number, this.unit);
		this.revs = el('div', 'mx-revs');
		this.revs.append(el('i'));
		corner.append(this.speed, this.revs);

		this.waypoint = new Waypoint(this.node);
		this.flash = el('div', 'mx-hurt');
		this.line = el('div', 'mx-message');
		this.line.setAttribute('role', 'status');
		this.count = el('div', 'mx-count');
		this.count.hidden = true;
		this.hint = el('div', 'mx-hint');
		this.node.append(this.flash, this.left, this.right, corner, this.count, this.hint, this.line);
	}

	_fillHint() {
		const { hint } = this.plan;
		this.hint.replaceChildren();
		const own = typeof hint === 'string' ? hint : '';
		// What gets the player going; the pause screen has them all.
		const controls = hint && !own ? controlsOf(this.game).slice(0, 3) : [];
		if (own) this.hint.textContent = own;
		else if (controls.length) this.hint.append(keyList(controls));
		// Shown in place of the keys where a finger plays.
		if (hint && !own && this.game.input?.aiming && !this.game.manifest.hud?.controls) this.hint.append(el('div', 'mx-tap', 'Tap to shoot'));
		this.hint.hidden = !own && !controls.length;
	}

	_speed(vehicle) {
		const { plan } = this;
		show(this.speed, !!plan.speed);
		const revs = plan.speed && vehicle && typeof vehicle.rpm === 'number' && vehicle.rpm > 0;
		show(this.revs, !!revs);
		if (!plan.speed) return;
		const { player, physics } = this.game;
		let speed = vehicle ? vehicle.speed : 0;
		if (!vehicle && player) {
			const v = physics && physics.velocityOf ? physics.velocityOf(player) : null;
			speed = v ? Math.hypot(v.x, v.y, v.z) : 0;
		}
		const { value, label } = formatSpeed(speed, plan.speed);
		say(this.number, value);
		say(this.unit, label);
		say(this.gear, formatGear(vehicle && vehicle.gear));
		if (!revs) return;
		const share = Math.min(1, vehicle.rpm / redlineOf(vehicle));
		this.revs.firstChild.style.setProperty('--mx-rev', share.toFixed(3));
	}

	_clock(rules) {
		const { plan } = this;
		show(this.clock, !!plan.timer && !!rules);
		if (plan.timer && rules) {
			const left = plan.timer === 'down' ? rules.timeLeft : null;
			say(this.clock, left === null ? formatTime(rules.clock, 1) : formatTimeLeft(left));
			this.clock.classList.toggle('mx-late', left !== null && left < 10 && rules.mode !== 'survive');
		}
		const course = rules && rules.course;
		show(this.lap.node, plan.lap && !!course);
		if (plan.lap && course) say(this.lap.value, course.laps > 0 ? `${Math.min(course.lap, course.laps)}/${course.laps}` : String(course.lap));
		const best = course && plan.timer ? course.best || (rules.mode === 'time_trial' && rules.record) || 0 : 0;
		show(this.best.node, best > 0);
		if (best > 0) say(this.best.value, formatTime(best));
	}

	/** Counting every collectible is not for every frame. */
	_remaining(rules) {
		const { plan, game } = this;
		show(this.remaining.node, plan.left && !!rules);
		if (!plan.left || !rules) return;
		const now = Math.floor(game.time.frame / 6);
		if (now !== this._leftAt) {
			this._leftAt = now;
			this._left = rules.collectiblesLeft;
		}
		say(this.remaining.value, String(this._left));
	}

	_health(health) {
		const { node, value } = this.health;
		show(node, !!this.plan.health && !!health);
		if (!this.plan.health || !health) return;
		const key = `${health.value}/${health.max}`;
		if (key === this._healthShown) return;
		this._healthShown = key;
		node.setAttribute('aria-label', `Health ${key}`);
		value.remove();
		this.meter?.remove();
		const pips = health.max <= MOST_PIPS && Number.isInteger(health.max);
		this.meter = el('span', pips ? 'mx-pips' : 'mx-bar');
		this.meter.style.opacity = '1';
		if (pips) for (let i = 0; i < health.max; i++) this.meter.append(el('i', i < health.value ? 'mx-full' : ''));
		else {
			const level = el('i');
			level.style.transform = `scaleX(${health.value / health.max})`;
			this.meter.append(level);
		}
		node.append(this.meter);
	}

	_countdown(rules, dt) {
		const left = rules ? rules.countdown : null;
		const number = left === null ? null : Math.max(1, Math.ceil(left - 1e-6));
		if (number !== this._count) {
			if (number === null) this._goFor = 0.8;
			this._count = number;
			this.count.textContent = number === null ? 'Go' : String(number);
			this.count.classList.toggle('mx-go', number === null);
			this.count.classList.remove('mx-tick');
			void this.count.offsetWidth;
			this.count.classList.add('mx-tick');
		} else if (this._goFor > 0) this._goFor -= dt;
		show(this.count, this.game.state === 'playing' && (number !== null || this._goFor > 0));
	}
}

/** `[W] [S] Drive` for each control. */
export function keyList(controls) {
	const list = el('ul', 'mx-keys');
	for (const { keys, does } of controls) {
		const item = el('li');
		for (const key of keys) item.append(el('kbd', '', key));
		item.append(el('span', '', does));
		list.append(item);
	}
	return list;
}
