// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT
//
// ChaseRig's idea of easing the heading and leaning towards where the car is
// really going comes from Patch's "Realistic car" (https://git.patch.gg/patch/car.git,
// src/view.js): MIT License, Copyright (c) 2026 Patch.

import * as THREE from 'three/webgpu';

import { HeightFollower, chaseFeel, chaseFrame, clamp, directionOf, ease, wrapAngle } from './math.js';

/**
 * A rig turns a subject into a view. `subject` (camera/subject.js) is the
 * target now: { base, center, up, heading, forwardSpeed, speed, velocity, size: { width, height, length }, quaternion }.
 * `look` is this frame's turn of the view in radians: { x, y, zoom }, right and up positive.
 * `update` fills `view`: { position, target | quaternion, fov, pivot? }; with a `pivot`, the
 * camera is pulled in to where nothing stands between the two.
 */
class Rig {
	constructor(options) {
		this.options = options;
		this.view = { position: new THREE.Vector3(), target: new THREE.Vector3(), quaternion: null, fov: options.fov || 55, pivot: null };
		this.zoom = 1;
	}
	snap(_subject) {}
	update(_subject, _dt, _look) {}
	/** The way the view faces, as a heading. From straight above, the way that is up the screen. */
	get bearing() {
		const { position, target, quaternion } = this.view;
		if (quaternion) turn.copy(quaternion);
		else turn.setFromRotationMatrix(looking.lookAt(position, target, UP));
		direction.set(0, 0, -1).applyQuaternion(turn);
		if (Math.hypot(direction.x, direction.z) < 0.05) direction.set(0, 1, 0).applyQuaternion(turn);
		return Math.atan2(direction.x, direction.z);
	}
	_zoom(look, low = 0.55, high = 2.6) {
		if (look.zoom) this.zoom = clamp(this.zoom * Math.exp(look.zoom * 0.0009), low, high);
	}
}

/** Behind a vehicle, or anything that goes where it points. */
export class ChaseRig extends Rig {
	constructor(options) {
		super(options);
		this.heading = 0;
		this.yaw = 0;
		this.pitch = 0;
		this._height = new HeightFollower();
		this._idle = 10;
		this._stretch = 1;
		this.view.pivot = new THREE.Vector3();
	}

	snap(subject) {
		this.heading = subject.heading ?? this.heading;
		this.yaw = this.pitch = 0;
		this._idle = 10;
		this._height.snap(subject.base.y);
		this._stretch = chaseFeel(subject.speed, 0).stretch;
		this._fov = null;
	}

	update(subject, dt, look) {
		this._zoom(look);
		// Backwards it keeps facing the way the car points. Forwards it leans towards where the car is
		// really going, so a slide shows as the car turning away from the view.
		let wanted = subject.heading;
		if (wanted === null || subject.up.y < 0.2) wanted = this.heading;
		else if (subject.forwardSpeed > 3) wanted += wrapAngle(Math.atan2(subject.velocity.x, subject.velocity.z) - wanted) * 0.55;
		this.heading = wrapAngle(this.heading + wrapAngle(wanted - this.heading) * ease(3.4, dt));

		// Looking round lasts while the player does it, then the view comes back behind.
		if (look.x || look.y) {
			this._idle = 0;
			this.yaw = wrapAngle(this.yaw - look.x);
			this.pitch = clamp(this.pitch - look.y, -0.25, 1.1);
		} else if ((this._idle += dt) > 1.2) {
			const back = ease(2.5 * clamp(subject.speed / 5, 0, 1), dt);
			this.yaw -= this.yaw * back;
			this.pitch -= this.pitch * back;
		}

		const frame = chaseFrame(subject.size);
		const feel = chaseFeel(subject.speed, this.options.fov || 55);
		this._stretch += (feel.stretch - this._stretch) * ease(2.5, dt);
		this._fov = this._fov ? this._fov + (feel.fov - this._fov) * ease(3, dt) : feel.fov;
		const distance = (this.options.distance || frame.distance) * this.zoom * this._stretch;
		const height = this.options.height ?? frame.height;

		// The car's place is taken as it is: only the angle, the height and the stretch are eased, so nothing lags at speed.
		const { view } = this;
		const ground = this._height.follow(subject.base.y, dt);
		const eye = subject.size.height * 0.7;
		const { x, z } = subject.base;
		const tilt = Math.atan2(height - eye, distance) + this.pitch;
		const away = Math.hypot(distance, height - eye);
		view.pivot.set(x, ground + eye, z);
		directionOf(this.heading + this.yaw, -tilt, direction);
		view.position.copy(view.pivot).addScaledVector(direction, -away);
		// A little ahead of the car, more with speed: the road matters, not the bumper.
		const ahead = (subject.size.length * 0.35 + clamp(subject.forwardSpeed, 0, 50) * 0.07) * Math.max(0, Math.cos(this.yaw));
		view.target.copy(view.pivot).addScaledVector(directionOf(this.heading, 0, direction), ahead);
		view.fov = this._fov;
	}
}

/** Round a character at arm's length: the mouse, the right stick or a finger turns it. Also the plain orbit of a scene. */
export class OrbitRig extends Rig {
	/** `options.auto`: radians a second it turns by itself until the player takes over. */
	constructor(options) {
		super(options);
		this.heading = options.heading ?? 0;
		this.pitch = options.pitch ?? 0.24;
		this._height = new HeightFollower();
		this._idle = 0;
		this._taken = false;
		/** How far right of the middle the subject stands, as a share of the distance: room for a menu's text on the left. */
		this.aside = 0;
		this.view.pivot = new THREE.Vector3();
	}

	snap(subject) {
		if (this.options.heading === undefined && subject.heading !== null) this.heading = wrapAngle(subject.heading + (this.options.from || 0));
		this._height.snap(subject.base.y);
	}

	update(subject, dt, look) {
		this._zoom(look);
		if (look.x || look.y) {
			this._idle = 0;
			this._taken = true;
			this.heading = wrapAngle(this.heading - look.x);
			this.pitch = clamp(this.pitch - look.y, -0.7, 1.35);
		} else this._idle += dt;
		if (this.options.auto && !this._taken) this.heading = wrapAngle(this.heading + this.options.auto * dt);
		// With no mouse on the view it drifts back behind a character on the move, but never swings right round.
		if (this.options.align && !look.captured && this._idle > 1 && subject.speed > 1 && subject.heading !== null) {
			const off = wrapAngle(subject.heading - this.heading);
			if (Math.abs(off) < 2.2) this.heading += off * ease(1.1, dt);
		}
		const { size } = subject;
		const reach = Math.max(size.height * 1.9, size.length * 1.4, size.width * 1.4, 1) + 0.7;
		const distance = (this.options.distance || clamp(reach, 2.4, 400)) * this.zoom;
		const { view } = this;
		view.pivot.copy(subject.base);
		view.pivot.y = this._height.follow(subject.base.y, dt, 12) + (this.options.height ?? size.height * (this.options.align ? 0.86 : 0.5));
		view.position.copy(view.pivot).addScaledVector(directionOf(this.heading, -this.pitch, direction), -distance);
		view.target.copy(view.pivot);
		if (this.aside) {
			directionOf(this.heading + Math.PI / 2, 0, direction).multiplyScalar(this.aside * distance);
			view.position.add(direction);
			view.target.add(direction);
		}
		view.fov = this.options.fov || 55;
	}
}

/** Through the eyes of a character, or from the bonnet of a vehicle. */
export class FirstPersonRig extends Rig {
	constructor(options) {
		super(options);
		this.heading = 0;
		this.pitch = 0;
		this.yaw = 0;
		this._height = new HeightFollower();
		this.view.quaternion = new THREE.Quaternion();
	}

	snap(subject) {
		this.heading = subject.heading ?? this.heading;
		this.pitch = this.yaw = 0;
		this._height.snap(subject.base.y);
	}

	update(subject, dt, look) {
		const { view, options } = this;
		const { size } = subject;
		// Wider than the other views' 55: from the inside that feels like a tunnel.
		view.fov = options.fov || 68;
		if (!subject.isVehicle) {
			this.heading = wrapAngle(this.heading - look.x);
			this.pitch = clamp(this.pitch + look.y, -1.45, 1.45);
			view.position.copy(subject.base);
			view.position.y = this._height.follow(subject.base.y, dt, 18) + (options.height ?? size.height * 0.92);
			view.quaternion.setFromEuler(euler.set(this.pitch, this.heading + Math.PI, 0));
			return;
		}
		this.yaw = clamp(this.yaw - look.x, -2.4, 2.4);
		this.pitch = clamp(this.pitch + look.y, -0.6, 0.6);
		if (!look.x && !look.y) {
			const back = ease(2.5, dt);
			this.yaw -= this.yaw * back;
			this.pitch -= this.pitch * back;
		}
		// Rides with the body: over the front of the car, just above the bonnet.
		directionOf(subject.localHeading, 0, direction).multiplyScalar(size.length * 0.2);
		direction.y = size.height * 0.34;
		view.position.copy(direction).applyQuaternion(subject.quaternion).add(subject.center);
		view.quaternion.copy(subject.quaternion).multiply(turn.setFromEuler(euler.set(this.pitch, subject.localHeading + Math.PI + this.yaw, 0)));
	}
}

/** From above, with the same side of the world always up the screen. `distance` is the height, `heading` (degrees) turns the map. */
export class TopDownRig extends Rig {
	constructor(options) {
		super(options);
		// Up the screen is -Z, Blender's +Y.
		this.heading = Math.PI + THREE.MathUtils.degToRad(options.heading || 0);
		this.lead = new THREE.Vector3();
	}

	snap() {
		this.lead.set(0, 0, 0);
	}

	update(subject, dt, look) {
		this._zoom(look, 0.4, 3);
		const height = (this.options.distance || clamp(Math.max(subject.size.length, subject.size.height) * 5, 12, 60)) * this.zoom;
		// More of what is coming than of what is behind.
		const lead = clamp(subject.speed * 0.4, 0, height * 0.3) / Math.max(subject.speed, 0.001);
		this.lead.x += (subject.velocity.x * lead - this.lead.x) * ease(1.8, dt);
		this.lead.z += (subject.velocity.z * lead - this.lead.z) * ease(1.8, dt);
		const { view } = this;
		view.target.copy(subject.base).add(this.lead);
		const tilt = THREE.MathUtils.degToRad(clamp(this.options.tilt ?? 20, 0.5, 80));
		view.position.copy(view.target).addScaledVector(directionOf(this.heading, 0, direction), -Math.sin(tilt) * height);
		view.position.y += Math.cos(tilt) * height;
		view.fov = this.options.fov || 55;
	}
}

/** A camera placed in the scene. `track`: it stays where it is and turns to watch the target. */
export class FixedRig extends Rig {
	constructor(options, node) {
		super(options);
		this.node = node;
		this.view.quaternion = options.track ? null : new THREE.Quaternion();
	}

	update(subject) {
		const { node, view, options } = this;
		// The object, or the camera hanging under it (glTF puts one below a turned node).
		let camera = null;
		node.traverse((child) => {
			if (!camera && child.isCamera) camera = child;
		});
		const from = camera || node;
		from.updateWorldMatrix(true, false);
		from.matrixWorld.decompose(view.position, turn, scale);
		if (view.quaternion) view.quaternion.copy(turn);
		else view.target.copy(subject.center);
		view.fov = options.fov || (camera && camera.isPerspectiveCamera ? camera.fov : 55);
	}
}

const UP = new THREE.Vector3(0, 1, 0);
const direction = new THREE.Vector3();
const looking = new THREE.Matrix4();
const scale = new THREE.Vector3();
const turn = new THREE.Quaternion();
const euler = new THREE.Euler(0, 0, 0, 'YXZ');
