// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Component } from '../core/component.js';
import { isUnder } from '../core/family.js';
import { localBox, matchesFilter } from './util.js';

/** Something that reacts to what comes into it. The physics package makes the sensor; it follows the entity's shape, or its `body`. */
export class Zone extends Component {
	// After `body` and `vehicle`: an entity's own body is there first.
	static order = 10;

	init() {
		this.inside = new Set();
		this._stops = [
			this.entity.on('trigger_enter', (event) => this._event(event, true)),
			this.entity.on('trigger_exit', (event) => this._event(event, false)),
		];
		const { physics } = this.game;
		if (physics && physics.ensureSensor) physics.ensureSensor(this.entity, { shape: this.props.shape, size: this.props.size });
	}

	/** Who counts: a tag, an entity id, "player" or "any". */
	accepts(other) {
		return matchesFilter(this.game, other, this.props.filter);
	}

	entered(_other) {}
	exited(_other) {}

	dispose() {
		for (const stop of this._stops || []) stop();
		if (this.inside) this.inside.clear();
	}

	_event(event, enter) {
		const other = event && event.other;
		// A `trigger` that is someone else's is this entity walking into that one.
		if (event && event.trigger && event.trigger !== this.entity) return;
		if (!this.enabled || !other || !this.accepts(other)) return;
		if (enter) {
			// A saw on the front of a car doesn't cut that car: what carries a zone is no visitor.
			if (!this.entity.active || this.inside.has(other) || isUnder(this.entity, other)) return;
			this.inside.add(other);
			this.entered(other);
		} else if (this.inside.delete(other)) this.exited(other);
	}
}

export class Trigger extends Zone {
	static type = 'trigger';
	static defaults = { on_enter: [], on_exit: [], once: false, filter: 'player' };

	entered(other) {
		if (this.props.once && this._entered) return;
		this._entered = true;
		this.game.runActions(this.props.on_enter, { entity: this.entity, other });
	}

	exited(other) {
		if (this.props.once && this._exited) return;
		this._exited = true;
		this.game.runActions(this.props.on_exit, { entity: this.entity, other });
	}

	snapshot() {
		return { inside: [...this.inside].map((entity) => entity.id), fired: !!this._entered };
	}
}

/** A coin, a gem, a key: turns, bobs, and is gone once the player touches it. */
export class Collectible extends Zone {
	static type = 'collectible';
	static defaults = { value: 1, var: 'score', spin: 1.5, bob: 0.15, sound: 'pickup', respawn: 0, on_collect: [] };

	init() {
		/** Collected at least once: what "every collectible" in collect mode counts. */
		this.taken = false;
		const { object3d } = this.entity;
		this._home = object3d.position.clone();
		this._turned = object3d.quaternion.clone();
		this._time = 0;
		// Turn about the middle of the model, wherever its origin was left.
		const box = localBox(object3d);
		this._middle = box.isEmpty() ? new THREE.Vector3() : box.getCenter(new THREE.Vector3()).multiply(object3d.scale);
		super.init();
	}

	entered(other) {
		const { game, entity, props } = this;
		if (game.state !== 'playing') return;
		this.taken = true;
		this.inside.clear();
		entity.setActive(false);
		if (props.value) game.vars.add(props.var, props.value);
		if (props.sound) game.audio?.play(props.sound);
		game.runActions(props.on_collect, { entity, other });
		entity.emit('collected', { by: other });
		if (props.respawn > 0) this._cancel = game.systems.get('gameplay')?.after(props.respawn, () => entity.setActive(true), entity);
	}

	update(dt) {
		const { spin, bob } = this.props;
		// A coin with a mover, or on a falling body, is moved by that instead.
		if (this.entity.has('mover')) return;
		if (!spin && !bob) return;
		this._time += dt;
		const { object3d } = this.entity;
		const turn = quaternion.setFromAxisAngle(UP, this._time * spin);
		object3d.quaternion.copy(turn).multiply(this._turned);
		const before = middle.copy(this._middle).applyQuaternion(this._turned);
		const after = turned.copy(this._middle).applyQuaternion(object3d.quaternion);
		object3d.position.copy(this._home).add(before).sub(after);
		object3d.position.y += Math.sin(this._time * 2.4) * bob;
	}

	dispose() {
		if (this._cancel) this._cancel();
		super.dispose();
	}

	snapshot() {
		return { taken: this.taken };
	}
}
const UP = new THREE.Vector3(0, 1, 0);
const quaternion = new THREE.Quaternion();
const middle = new THREE.Vector3();
const turned = new THREE.Vector3();

/** A gate on the course, and the place the player comes back to. The rules decide what passing it means. */
export class Checkpoint extends Zone {
	static type = 'checkpoint';
	static defaults = { index: 0, filter: 'player' };

	entered(other) {
		this.game.rules?.passCheckpoint(this.entity, other);
	}
}

/** The end of the level. In a race it counts only once every checkpoint has been passed. */
export class Goal extends Zone {
	static type = 'goal';
	static defaults = { on_reach: [{ do: 'win' }], filter: 'player' };

	entered(other) {
		const { rules } = this.game;
		if (rules && !rules.goalOpen) {
			this.game.emit('message', { text: 'Missed a checkpoint', seconds: 2 });
			return;
		}
		if (rules) rules.atGoal = true;
		this.game.runActions(this.props.on_reach, { entity: this.entity, other });
		if (rules) rules.atGoal = false;
	}
}

/** The same visitor is hurt again this often while it stays inside. */
const HAZARD_EVERY = 1;

/** Lava, spikes, a saw: takes health from what has a `health`, and sends anything else back to where it last was safe. */
export class Hazard extends Zone {
	static type = 'hazard';
	static defaults = { damage: 1, on_hit: [], filter: '' };

	init() {
		this._hits = new Map();
		super.init();
	}

	/** By default the player, and anything with health. */
	accepts(other) {
		if (this.props.filter) return super.accepts(other);
		return matchesFilter(this.game, other, 'player') || other.has('health');
	}

	entered(other) {
		// Bouncing on the edge is one hit, not one per bounce.
		if (this.game.time.elapsed - (this._hits.get(other) ?? -Infinity) >= HAZARD_EVERY / 2) this._hit(other);
	}

	fixedUpdate() {
		for (const other of [...this.inside]) {
			if (other.destroyed || !other.active) this.inside.delete(other);
			else if (this.game.time.elapsed - (this._hits.get(other) ?? -Infinity) >= HAZARD_EVERY) this._hit(other);
		}
	}

	_hit(other) {
		const { game, entity, props } = this;
		// Two hazards that meet cost one life: whoever the first one sent back is gone before the second is heard.
		if (game.state !== 'playing' || game.rules?.justPutBack(other)) return;
		this._hits.set(other, game.time.elapsed);
		game.audio?.play('hit');
		game.runActions(props.on_hit, { entity, other });
		const health = other.get('health');
		if (props.damage !== 'respawn' && health) health.damage(Number(props.damage) || 0, entity);
		else game.rules?.loseLife(other);
	}
}
