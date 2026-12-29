// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Component } from '../core/component.js';

// A static or kinematic body follows its object (src/physics/record.js), so these only move the
// object, in the fixed step: the body goes along and carries what stands on it.

/**
 * Where a mover is after `time` seconds, as an offset from its start.
 * `points`: the offsets it visits in order, the start ([0, 0, 0]) first.
 * pingpong goes there and back, loop closes the path back to the start, once stops at the end;
 * `pause` is a wait at each end of the path (for a loop: at the start).
 */
export function moverOffset(points, { speed = 2, mode = 'pingpong', pause = 0 }, time, target = new THREE.Vector3()) {
	const path = mode === 'loop' ? [...points, points[0]] : points;
	const lengths = [];
	let total = 0;
	for (let i = 1; i < path.length; i++) {
		lengths.push(path[i].distanceTo(path[i - 1]));
		total += lengths[i - 1];
	}
	if (total === 0 || !(speed > 0)) return target.copy(points[0]);
	const travel = total / speed;
	let along;
	if (mode === 'once') along = Math.min(time, travel);
	else if (mode === 'loop') along = Math.max(0, (time % (travel + pause)) - pause);
	else {
		const at = time % (2 * (travel + pause));
		if (at < travel) along = at;
		else if (at < travel + pause) along = travel;
		else along = Math.max(0, 2 * travel + pause - at);
	}
	let distance = along * speed;
	for (let i = 0; i < lengths.length; i++) {
		if (distance <= lengths[i] || i === lengths.length - 1) return target.lerpVectors(path[i], path[i + 1], lengths[i] ? Math.min(1, distance / lengths[i]) : 0);
		distance -= lengths[i];
	}
	return target.copy(path[path.length - 1]);
}

/** A thing that moves by itself is never a fixed body, whatever the manifest left out. Runs before the body is made. */
function makeKinematic(entity) {
	const body = entity.get('body');
	if (body && (body.props.type || 'static') === 'static') body.props.type = 'kinematic';
}

/** A platform, a lift, a patrolling hazard: carries what stands on it when it has a `body`. */
export class Mover extends Component {
	static type = 'mover';
	static defaults = { to: null, path: null, speed: 2, mode: 'pingpong', pause: 0 };
	// Before `body` (-100) makes its rigid body, and before anything riding on it moves.
	static order = -110;

	init() {
		const { to, path } = this.props;
		makeKinematic(this.entity);
		const points = path && path.length ? path : to ? [to] : [];
		if (!points.length) this.game.reportError(new Error('mover: needs `to` or `path`'), `${this.entity.id}.mover`);
		this.points = [new THREE.Vector3(), ...points.map((point) => new THREE.Vector3().fromArray(point))];
		this.home = this.entity.position.clone();
		this.time = 0;
		this._at = new THREE.Vector3();
	}

	fixedUpdate(dt) {
		this.time += dt;
		moverOffset(this.points, this.props, this.time, this._at);
		this.entity.position.copy(this._at.add(this.home));
	}
}

/** Turns about its own axis: a fan, a windmill, a spinning bar. */
export class Spinner extends Component {
	static type = 'spinner';
	static defaults = { axis: [0, 1, 0], speed: 1 };
	static order = -109;

	init() {
		makeKinematic(this.entity);
		this.axis = new THREE.Vector3().fromArray(this.props.axis);
		if (this.axis.lengthSq() === 0) this.axis.set(0, 1, 0);
		this.axis.normalize();
		this.home = this.entity.quaternion.clone();
		this.angle = 0;
		this._turn = new THREE.Quaternion();
	}

	fixedUpdate(dt) {
		this.angle = (this.angle + this.props.speed * dt) % (Math.PI * 2);
		this._turn.setFromAxisAngle(this.axis, this.angle);
		this.entity.quaternion.copy(this.home).multiply(this._turn);
	}
}

/** Plays a clip of the scene's animations on this entity's model. */
export class Animation extends Component {
	static type = 'animation';
	static defaults = { clip: '', loop: true, autoplay: true, speed: 1 };

	init() {
		this.mixer = new THREE.AnimationMixer(this.entity.object3d);
		this.current = null;
		if (this.props.autoplay) this.play(this.props.clip, { fade: 0 });
	}

	/** Play a clip by name, blending from the one that plays now. Without a name: the first clip that moves this entity. */
	play(name, { loop = this.props.loop, speed = this.props.speed, fade = 0.2 } = {}) {
		const clip = this._clip(name);
		if (!clip) return false;
		const action = this.mixer.clipAction(clip);
		const before = this.current;
		action.reset();
		action.enabled = true;
		action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, loop ? Infinity : 1);
		action.clampWhenFinished = !loop;
		action.timeScale = speed;
		// Backwards starts from the end.
		if (speed < 0) action.time = clip.duration;
		action.setEffectiveWeight(1).play();
		if (before && before !== action && fade > 0) before.crossFadeTo(action, fade, false);
		else if (before && before !== action) before.stop();
		this.current = action;
		return true;
	}

	stop() {
		if (this.current) this.current.stop();
		this.current = null;
	}

	update(dt) {
		if (this.current) this.mixer.update(dt);
	}

	snapshot() {
		return { clip: this.current ? this.current.getClip().name : null };
	}

	dispose() {
		if (!this.mixer) return;
		this.mixer.stopAllAction();
		this.mixer.uncacheRoot(this.entity.object3d);
	}

	_clip(name) {
		// A headless game has no clips, and nobody to see them.
		const clips = this.game.platform.animations;
		if (!clips) return null;
		const { object3d } = this.entity;
		const moves = (track) => {
			const { nodeName } = THREE.PropertyBinding.parseTrackName(track.name);
			return !!THREE.PropertyBinding.findNode(object3d, nodeName);
		};
		const clip = name ? clips.find((each) => each.name === name) : clips.find((each) => each.tracks.some(moves));
		if (!clip) {
			const known = clips.map((each) => each.name).join(', ') || 'none';
			this.game.reportError(new Error(`animation: no clip "${name || ''}" (the scene has: ${known})`), `${this.entity.id}.animation`);
			return null;
		}
		// One clip can move several objects: this entity plays its own part.
		const tracks = clip.tracks.filter(moves);
		if (tracks.length === clip.tracks.length) return clip;
		this._parts ||= new Map();
		if (!this._parts.has(clip)) this._parts.set(clip, new THREE.AnimationClip(clip.name, clip.duration, tracks));
		return this._parts.get(clip);
	}
}
