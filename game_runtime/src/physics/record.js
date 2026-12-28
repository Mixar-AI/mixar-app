// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { depthOf, worldPose, writeWorldPose } from './frames.js';

const position = new THREE.Vector3();
const quaternion = new THREE.Quaternion();
const turn = new THREE.Quaternion();
let nextId = 1;

/**
 * One entity's body, and how it and the entity's object follow each other.
 *
 * - A dynamic body leads: the object is written from it. Moving the object by hand teleports the body.
 * - A static or kinematic body follows its object, so a `mover`, an animation or a script just moves the object.
 * - A body with a `driver` (the character's) is moved by that component; the object is written from it.
 *
 * Between fixed steps the object holds the body's true pose. For drawing, it's put part of the way between the last two
 * steps, and set back before the next step, so `position.x += 1` in a fixed update never builds on a drawn pose.
 */
export class BodyRecord {
	/**
	 * @param {object} options
	 * @param {{ position: Vector3, quaternion: Quaternion }} [options.offset] The object's pose in the body's frame, when they differ.
	 * @param {object} [options.driver] The component that owns the body: { onTeleport(position, quaternion, nudged), onVelocity(v) }.
	 */
	constructor(entity, rigid, { type, surface = 'tarmac', offset = null, driver = null }) {
		this.id = nextId++;
		this.entity = entity;
		this.rigid = rigid;
		this.type = type;
		this.surface = surface;
		this.offset = offset;
		this.driver = driver;
		this.handles = [];
		this.hasSensor = false;
		/** Is any of it solid? Something solid is pushed along by the step; a sensor alone can simply be put somewhere. */
		this.hasBulk = false;
		/** Its colliders' shapes, for `PhysicsSystem.meets`. Null until somebody asks. */
		this.outline = null;
		this.depth = depthOf(entity.object3d);
		/** An object under another entity can move without its own position changing. */
		this.carried = !!entity.game.entityOf(entity.object3d.parent);
		/** Only sensors, on something its own body leads (a car, a character, a crate): it's put in place after the step. See `list`. */
		this.rides = false;
		/** Never write to the object: it's moved in frame hooks and drawn where they put it, or its parent carries it along. */
		this.frameDriven = this.carried && !this.leads;
		this.previous = { position: new THREE.Vector3(), quaternion: new THREE.Quaternion() };
		this.current = { position: new THREE.Vector3(), quaternion: new THREE.Quaternion() };
		this.written = { position: new THREE.Vector3(), quaternion: new THREE.Quaternion() };
		this.readObject(this.current);
		this.settle();
		this.remember();
	}

	get leads() {
		return this.type === 'dynamic' || !!this.driver;
	}

	/** The pose the body should have for the object to be where it is. */
	readObject(out) {
		worldPose(this.entity.object3d, out.position, out.quaternion);
		if (!this.offset) return;
		out.quaternion.multiply(turn.copy(this.offset.quaternion).invert());
		out.position.sub(position.copy(this.offset.position).applyQuaternion(out.quaternion));
	}

	readRigid(out) {
		const p = this.rigid.translation();
		const q = this.rigid.rotation();
		out.position.set(p.x, p.y, p.z);
		out.quaternion.set(q.x, q.y, q.z, q.w);
	}

	/** Forget the previous pose: nothing to draw between. */
	settle() {
		this.previous.position.copy(this.current.position);
		this.previous.quaternion.copy(this.current.quaternion);
	}

	remember() {
		this.written.position.copy(this.entity.object3d.position);
		this.written.quaternion.copy(this.entity.object3d.quaternion);
	}

	/** Did somebody else move the object since we last wrote it? */
	wasMoved() {
		const object = this.entity.object3d;
		return !object.position.equals(this.written.position) || !object.quaternion.equals(this.written.quaternion);
	}

	/** Write a body pose into the object. */
	write(pose) {
		quaternion.copy(pose.quaternion);
		position.copy(pose.position);
		if (this.offset) {
			position.add(this.scratch.copy(this.offset.position).applyQuaternion(quaternion));
			quaternion.multiply(this.offset.quaternion);
		}
		writeWorldPose(this.entity.object3d, position, quaternion);
		this.remember();
	}

	/** Write the pose `alpha` of the way from the last step to this one. */
	draw(alpha) {
		this.between.position.lerpVectors(this.previous.position, this.current.position, alpha);
		this.between.quaternion.slerpQuaternions(this.previous.quaternion, this.current.quaternion, alpha);
		this.write(this.between);
	}
}
BodyRecord.prototype.scratch = new THREE.Vector3();
BodyRecord.prototype.between = { position: new THREE.Vector3(), quaternion: new THREE.Quaternion() };
