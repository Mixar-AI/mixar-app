// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { axisVector, headingOf, localBox } from '../gameplay/util.js';
import { ease } from './math.js';

/** Farther than this in one frame, beyond what its speed explains, is a jump: the camera cuts instead of flying there. */
const JUMP = 6;

/**
 * What the camera follows, measured once and read every frame. Its velocity
 * comes from the drawn positions, so it is right for anything that moves,
 * whatever moves it.
 */
export class Subject {
	constructor(entity) {
		this.entity = entity;
		this.isVehicle = entity.has('vehicle');
		this.position = new THREE.Vector3();
		this.quaternion = new THREE.Quaternion();
		this.center = new THREE.Vector3();
		/** Below the middle, at the foot of the model, whichever way up it is. */
		this.base = new THREE.Vector3();
		this.up = new THREE.Vector3(0, 1, 0);
		this.velocity = new THREE.Vector3();
		this.heading = 0;
		this.speed = 0;
		this.forwardSpeed = 0;
		this._last = null;
		this._scale = new THREE.Vector3();
		this._forward = axisVector(this.isVehicle ? entity.get('vehicle').props.forward : '+z');
		this.localHeading = headingOf(this._forward) ?? 0;
		this._measure();
	}

	/** Read the target as it stands. Returns true when it has jumped. */
	read(dt) {
		const { object3d } = this.entity;
		object3d.updateWorldMatrix(true, false);
		object3d.matrixWorld.decompose(this.position, this.quaternion, this._scale);
		this.center.copy(this._middle).applyMatrix4(object3d.matrixWorld);
		this.base.copy(this.center);
		this.base.y -= this.size.height / 2;
		this.up.set(0, 1, 0).applyQuaternion(this.quaternion);
		const facing = forward.copy(this._forward).applyQuaternion(this.quaternion);
		this.heading = headingOf(facing) ?? this.heading;

		let jumped = false;
		if (this._last && dt > 0) {
			const moved = step.subVectors(this.position, this._last);
			jumped = moved.length() > JUMP + this.speed * dt * 4;
			if (jumped) this.velocity.set(0, 0, 0);
			else this.velocity.lerp(moved.divideScalar(dt), ease(14, dt));
		}
		if (!this._last || dt > 0) (this._last ||= new THREE.Vector3()).copy(this.position);
		this.speed = Math.hypot(this.velocity.x, this.velocity.z);
		this.forwardSpeed = this.velocity.dot(facing);
		return jumped;
	}

	/** It was just put where it stands, at rest: how it got there is no speed of its own. Returns whether that's a jump from where it was last seen. */
	placed() {
		const from = this._last;
		this._last = null;
		this.velocity.set(0, 0, 0);
		this.read(0);
		return !!from && from.distanceTo(this.position) > JUMP;
	}

	_measure() {
		const { entity } = this;
		const box = localBox(entity.object3d);
		const character = entity.get('character');
		const size = new THREE.Vector3(1, 1, 1);
		this._middle = new THREE.Vector3();
		if (!box.isEmpty()) {
			box.getCenter(this._middle);
			box.getSize(size).multiply(entity.object3d.getWorldScale(new THREE.Vector3()));
		} else if (character) {
			// A capsule with no model: it stands on its origin.
			size.set(0.7, character.props.height || 1.8, 0.7);
			this._middle.y = size.y / 2;
		}
		const sideways = Math.abs(this._forward.x) > 0.5;
		this.size = { height: Math.max(size.y, 0.2), length: sideways ? size.x : size.z, width: sideways ? size.z : size.x };
	}
}

/** The scene as something to look at, for a game with no player: its middle, standing still. */
export function sceneSubject(scene) {
	const box = scene ? localBox(scene) : new THREE.Box3();
	const size = new THREE.Vector3(10, 4, 10);
	const center = new THREE.Vector3();
	if (!box.isEmpty()) {
		box.getSize(size);
		box.getCenter(center);
	}
	// A ground plane a kilometre wide is not the subject.
	const most = 120;
	const height = Math.min(Math.max(size.y, 0.2), most);
	return {
		entity: null, isVehicle: false, center, base: center.clone().setY(center.y - height / 2), position: center,
		quaternion: new THREE.Quaternion(), up: new THREE.Vector3(0, 1, 0), velocity: new THREE.Vector3(),
		heading: null, localHeading: 0, speed: 0, forwardSpeed: 0,
		size: { height, length: Math.min(size.z, most), width: Math.min(size.x, most) },
		read: () => false,
		placed: () => false,
	};
}

const forward = new THREE.Vector3();
const step = new THREE.Vector3();
