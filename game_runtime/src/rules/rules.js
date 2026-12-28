// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { System } from '../core/system.js';
import { headingOf, place, worldForward, worldPosition, worldQuaternion } from '../gameplay/util.js';
import { recall, remember } from '../ui/store.js';
import { Course } from './race.js';

export const RULE_DEFAULTS = {
	mode: 'free', laps: 3, time_limit: 0, target_score: 0, lives: 0, fall_y: -30, countdown: 3,
	/** What the end of `time_limit` is: "win", "lose", or null for what suits the mode. */
	on_time_up: null,
	var: 'score', on_win: [], on_lose: [],
};
const MODES = ['free', 'race', 'time_trial', 'collect', 'reach_goal', 'survive'];
/** Below this, which way the player is moving says nothing. */
const MOVING = 2;
/** A hair more than a rounding error of the summed steps. */
const SLACK = 1e-6;

const tenth = (seconds) => Math.floor(seconds * 10 + SLACK) / 10;

/**
 * The goal of the game: what wins, what loses, where the player comes back.
 * Everything counts in fixed steps, so a playtest's fast-forward plays by the
 * same rules as a person at 60 frames a second.
 */
export class RulesSystem extends System {
	static id = 'rules';
	static order = 200;

	constructor(game) {
		super(game);
		this.props = { ...RULE_DEFAULTS };
		for (const [name, value] of Object.entries(game.manifest.rules || {})) if (value !== null && value !== undefined) this.props[name] = value;
		this.mode = MODES.includes(this.props.mode) ? this.props.mode : 'free';
		/** Seconds played, exactly. The var `time` follows it in tenths. A race counts from "go". */
		this.clock = 0;
		/** Seconds until "go", or null when nothing is holding the player. */
		this.countdown = null;
		/** The checkpoint entity passed last, or null. */
		this.lastCheckpoint = null;
		this.course = null;
		/** The best lap this browser has seen (time_trial), or null. */
		this.record = null;
		/** The best end score this browser has seen, or null; the var `best_score`. A race is about time and keeps none. */
		this.best = null;
		/** Whether the game that just ended set it. */
		this.isBest = false;
		this._safe = null;
		this._starts = new Map();
		this._fallen = false;
		/** Entity -> the step it was last put back in. */
		this._back = new Map();
		/** True while a goal runs its `on_reach` list. */
		this.atGoal = false;
		/** Something was collected, and since then a collectible may have been destroyed. */
		this._found = false;
		this._recount = false;
		this._stops = [];
	}

	get isRace() {
		return this.mode === 'race' || this.mode === 'time_trial';
	}

	/** Whether the score is the result of this game, so that even a 0 is worth saying at the end. */
	get isScored() {
		return !this.isRace && (this.props.on_time_up === 'win' || this.props.target_score > 0);
	}

	/** Lives left, or 0 when the game has none. */
	get lives() {
		return this.props.lives > 0 ? this.game.vars.get('lives') : 0;
	}

	init() {
		const { game, props } = this;
		if (this.mode !== props.mode) game.reportError(new Error(`rules: no mode "${props.mode}" (${MODES.join(', ')})`), 'manifest');
		if (this.mode === 'survive' && !(props.time_limit > 0)) game.reportError(new Error('rules: survive needs a `time_limit`'), 'manifest');
		for (const [name, value] of Object.entries({ score: 0, time: 0, lap: this.isRace ? 1 : 0, checkpoint: 0, best_lap: 0, lives: props.lives })) {
			if (!game.vars.has(name)) game.vars.set(name, value);
		}
		if (!this.isRace) {
			this.best = recall(game, 'best_score');
			game.vars.set('best_score', this.best ?? 0);
		}
		this._stops.push(
			// After every component's own `start`, before the first step.
			game.on('start', () => this._begin()),
			game.on('entity_created', ({ entity }) => this._remember(entity)),
			game.on('collected', () => {
				this._found = true;
				this._checkCollected();
			}),
			// The last one left may go with the gate it hangs on, and then nobody could ever find it. One only switched off may be back.
			game.on('entity_destroyed', ({ entity }) => {
				this._recount = true;
				this._starts.delete(entity);
				this._back.delete(entity);
			}),
			game.on('var_changed', ({ name }) => {
				if (name === props.var) this._checkScore();
			}),
			game.on('state', ({ state }) => this._ended(state)),
		);
	}

	ready() {
		if (!this.isRace) return;
		const indices = this._having('checkpoint').map((entity) => entity.get('checkpoint').props.index);
		const toGoal = this._having('goal').length > 0;
		this.course = new Course(indices, toGoal ? 1 : this.props.laps, toGoal);
		if (!indices.length && !toGoal) this.game.reportError(new Error(`rules: ${this.mode} needs \`checkpoint\` entities or a \`goal\``), 'manifest');
		if (this.mode === 'time_trial') this.record = recall(this.game, 'best_lap');
	}

	/** The entity to head for now: the next checkpoint, then the goal. Null when the game does not say. */
	get waypoint() {
		if (this.course && !(this.goalOpen && this._having('goal').length)) {
			const { next } = this.course;
			return next === null ? null : this._having('checkpoint').find((entity) => entity.get('checkpoint').props.index === next) || null;
		}
		if (!this.isRace && this.mode !== 'reach_goal') return null;
		return this._having('goal').find((entity) => entity.active) || null;
	}

	/** Whether reaching a goal counts yet: in a race, not before every checkpoint. */
	get goalOpen() {
		return !this.course || this.course.order.length < 2 || this.course.complete;
	}

	/** What a HUD's clock shows: seconds left where time runs out, else seconds played. */
	get timeLeft() {
		if (!(this.props.time_limit > 0)) return null;
		const left = this.props.time_limit - this.clock;
		return left > SLACK ? left : 0;
	}

	/** Collectibles nobody has taken yet. A switched-off prefab is not one of them. */
	get collectiblesLeft() {
		return this._having('collectible').filter((entity) => entity.active && !entity.get('collectible').taken).length;
	}

	// --- Coming back
	/**
	 * Put an entity back: the player at the last checkpoint, else its `spawn`, else where it started. Costs nothing. One that
	 * had no health left gets it all back, or it would walk on with none and nothing could hurt it again.
	 */
	respawn(entity = this.game.player) {
		if (!entity || entity.destroyed) return;
		this._back.set(entity, this.game.time.steps);
		const health = entity.get('health');
		if (health && health.value <= 0) health.refill();
		const pose = (entity === this.game.player && this._safe) || this._startOf(entity);
		if (!pose) return;
		place(this.game, entity, pose);
		entity.emit('respawn', {});
	}

	/** Whether an entity was put back in this step or the one before: what still reports it where it was is out of date. */
	justPutBack(entity) {
		return this.game.time.steps - (this._back.get(entity) ?? -Infinity) <= 1;
	}

	/**
	 * The player fell, or was caught by a hazard: a life if the game counts
	 * them, then back to safety. Returns false when that was the last one.
	 */
	loseLife(entity = this.game.player) {
		const { game } = this;
		if (!entity) return true; // a game with no player has nobody to lose one
		if (entity === game.player && this.props.lives > 0) {
			if (game.state !== 'playing') return false;
			const left = Math.max(0, game.vars.add('lives', -1));
			if (left === 0) {
				game.lose({ message: 'No lives left', reason: 'lives' });
				return false;
			}
		}
		this.respawn(entity);
		return true;
	}

	/** A `checkpoint` entity was entered by `by`. */
	passCheckpoint(entity, by = this.game.player) {
		const { game, course } = this;
		if (game.state !== 'playing' || !by || by !== game.player) return;
		const { index } = entity.get('checkpoint').props;
		let result = 'checkpoint';
		if (course) {
			result = course.pass(index, this.clock);
			if (result === 'again') return;
			if (result === 'wrong') {
				game.emit('message', { text: 'Missed a checkpoint', seconds: 2 });
				return;
			}
		} else if (entity === this.lastCheckpoint) return;

		this.lastCheckpoint = entity;
		this._safe = this._poseNow(by);
		game.vars.set('checkpoint', index);
		if (result !== 'start') game.audio?.play('checkpoint');
		entity.emit('checkpoint', { index, lap: course ? course.lapTimes.length + (result === 'lap' || result === 'finish' ? 0 : 1) : 0, by });
		if (result === 'lap' || result === 'finish') this._lapDone(result);
	}

	// --- The loop
	fixedUpdate(dt) {
		const { game } = this;
		if (this.countdown !== null) this._countDown(dt);
		const input = game.input;
		if (input && game.player && input.pressed('reset')) {
			// The vehicle listens to `reset` too: this press is spent.
			input.consume?.('reset');
			this.respawn();
		}
	}

	postPhysics(dt) {
		const { game, props } = this;
		if (this.countdown !== null) return;
		this.clock += dt;
		game.vars.set('time', tenth(this.clock));
		this._checkFall();
		if (this._recount) {
			this._recount = false;
			if (this._found) this._checkCollected();
		}
		if (props.time_limit > 0 && this.clock >= props.time_limit - SLACK) this._timeUp();
	}

	snapshot() {
		const { course } = this;
		return {
			mode: this.mode,
			clock: Math.round(this.clock * 1000) / 1000,
			countdown: this.countdown === null ? null : Math.round(this.countdown * 100) / 100,
			last_checkpoint: this.lastCheckpoint ? this.lastCheckpoint.id : null,
			waypoint: this.waypoint ? this.waypoint.id : null,
			...(course ? { laps: course.laps, next_checkpoint: course.next, lap_times: course.lapTimes.map((time) => Math.round(time * 1000) / 1000) } : {}),
			...(this.mode === 'collect' ? { collectibles_left: this.collectiblesLeft } : {}),
		};
	}

	dispose() {
		for (const stop of this._stops) stop();
		this._stops = [];
		this.game.input?.hold?.(false);
	}

	// --- Internals
	_having(type) {
		return [...this.game.entities.values()].filter((entity) => entity.has(type));
	}

	/** Play begins: everything with a `spawn` goes to it, and the count starts. */
	_begin() {
		const { game, props } = this;
		for (const spawn of this._having('spawn')) {
			const pose = { position: worldPosition(spawn), quaternion: worldQuaternion(spawn) };
			for (const entity of game.entities.values()) {
				if (this._starts.has(entity) || entity === spawn || !spawn.get('spawn').isFor(entity)) continue;
				this._starts.set(entity, pose);
				place(game, entity, pose);
			}
		}
		for (const entity of game.entities.values()) this._remember(entity);
		const start = game.player ? worldPosition(game.player).y : 0;
		// A level built far below 0 is not a fall.
		this._floor = start < props.fall_y + 1 ? start - 30 : props.fall_y;
		if (this.isRace && props.countdown > 0) {
			this.countdown = props.countdown;
			game.input?.hold?.(true);
			game.audio?.play('countdown');
		}
	}

	/** Note where a thing that can move starts. */
	_remember(entity) {
		const comesBack = entity === this.game.player || ['body', 'vehicle', 'character', 'health'].some((type) => entity.has(type));
		if (!comesBack || this._starts.has(entity)) return;
		this._starts.set(entity, this._poseNow(entity, false));
	}

	_startOf(entity) {
		return this._starts.get(entity) || null;
	}

	/** Where an entity is now, facing the way it is going (or, at rest, the way it faces). */
	_poseNow(entity, moving = true) {
		const { game } = this;
		const position = worldPosition(entity);
		if (!moving) return { position, quaternion: worldQuaternion(entity), yaw: entity.has('vehicle') ? headingOf(worldForward(entity)) : null };
		const velocity = game.physics?.velocityOf?.(entity);
		const speed = velocity ? Math.hypot(velocity.x, velocity.z) : 0;
		return { position, yaw: headingOf(speed > MOVING ? velocity : worldForward(entity, new THREE.Vector3())) };
	}

	_countDown(dt) {
		const before = Math.ceil(this.countdown - SLACK);
		this.countdown -= dt;
		const after = Math.ceil(this.countdown - SLACK);
		if (after <= 0) {
			this.countdown = null;
			this.game.input?.hold?.(false);
			this.game.audio?.play('go');
		} else if (after !== before) this.game.audio?.play('countdown');
	}

	_checkFall() {
		const { player } = this.game;
		if (!player || !player.active) return;
		const below = worldPosition(player, spot).y < this._floor;
		// One fall is one life, however long it takes to be put back.
		if (below && !this._fallen) {
			this._fallen = true;
			this.loseLife(player);
		} else if (!below) this._fallen = false;
	}

	_lapDone(result) {
		const { game, course } = this;
		const time = course.lapTimes.at(-1);
		game.vars.set('best_lap', Math.round(course.best * 1000) / 1000);
		this._record(time);
		game.emit('lap', { lap: course.lapTimes.length, time, best: course.best });
		if (result === 'finish') game.win({ message: this.mode === 'race' ? 'Race finished' : 'Time trial finished', reason: 'laps', time: this.clock });
		else game.vars.set('lap', course.lap);
	}

	/** Time trial: keep the best lap (point to point: the best run) this browser has seen. */
	_record(time) {
		if (this.mode !== 'time_trial' || (this.record !== null && time >= this.record)) return;
		this.record = time;
		remember(this.game, 'best_lap', time);
	}

	_checkScore() {
		const { target_score: target } = this.props;
		if (target > 0 && Number(this.game.vars.get(this.props.var)) >= target) this.game.win({ reason: 'score' });
	}

	_checkCollected() {
		if (this.mode === 'collect' && !(this.props.target_score > 0) && this.collectiblesLeft === 0) this.game.win({ message: 'You found them all', reason: 'collected' });
	}

	_timeUp() {
		const { game } = this;
		const { on_time_up: ending } = this.props;
		if (ending === 'win') game.win({ message: "Time's up", reason: 'time' });
		else if (ending === 'lose') game.lose({ message: 'Out of time', reason: 'time' });
		else if (this.mode === 'survive') game.win({ message: 'You made it', reason: 'time' });
		// An endless time trial is over when the time is, and any lap is a result.
		else if (this.mode === 'time_trial' && this.course.laps === 0 && this.course.lapTimes.length) game.win({ message: 'Time', reason: 'time' });
		else game.lose({ message: 'Out of time', reason: 'time' });
	}

	/** The `on_win` and `on_lose` lists, however the end came about. */
	_ended(state) {
		if (state !== 'won' && state !== 'lost') return;
		const { player } = this.game;
		// From A to B there are no laps: the run itself is the time to beat, if it was the goal that won.
		if (state === 'won' && this.course && !this.course.lapTimes.length && this.atGoal) this._record(this.clock);
		this.game.runActions(state === 'won' ? this.props.on_win : this.props.on_lose, { entity: player, other: player });
		this._keepScore(); // last: those lists may add a bonus
	}

	/** The score the game ended with, won or lost, if it beats every one before it. */
	_keepScore() {
		const score = Number(this.game.vars.get(this.props.var));
		if (this.isRace || !Number.isFinite(score) || score <= (this.best ?? 0)) return;
		this.best = score;
		this.isBest = true;
		this.game.vars.set('best_score', score);
		remember(this.game, 'best_score', score);
	}
}

const spot = new THREE.Vector3();
