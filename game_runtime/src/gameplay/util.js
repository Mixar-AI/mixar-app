// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { carrierOf } from '../core/family.js';

const UP = new THREE.Vector3(0, 1, 0);
const vector = new THREE.Vector3();

/** The entity an action or a prop names: "player", "self", "parent" (the nearest entity above self), "other" or an entity id. Null if there is none. */
export function resolveTarget(game, target, context = {}) {
	switch (target) {
		case undefined:
		case null:
		case '':
		case 'other':
			return context.other || null;
		case 'self':
			return context.entity || null;
		case 'parent':
			return context.entity ? carrierOf(context.entity) : null;
		case 'player':
			return game.player;
		default:
			return game.find(target);
	}
}

/** Whether `other` counts for a `filter`: "any", "player", a tag or an entity id. */
export function matchesFilter(game, other, filter = 'player') {
	if (!other) return false;
	if (!filter || filter === 'any') return true;
	if (other.hasTag(filter) || other.id === filter) return true;
	return filter === 'player' && other === game.player;
}

/** Where an entity is in the world, whatever it is parented to. */
export function worldPosition(entity, target = new THREE.Vector3()) {
	return entity.object3d.getWorldPosition(target);
}

export function worldQuaternion(entity, target = new THREE.Quaternion()) {
	return entity.object3d.getWorldQuaternion(target);
}

/** "+z", "-x"... as a unit vector: the way a model faces in its own space. */
export function axisVector(name, target = new THREE.Vector3()) {
	const match = /^([+-]?)([xyz])$/i.exec(String(name || '+z').trim());
	target.set(0, 0, 0);
	if (!match) return target.set(0, 0, 1);
	target[match[2].toLowerCase()] = match[1] === '-' ? -1 : 1;
	return target;
}

/** The way an entity faces, in the world. Only a vehicle says which way its model points; everything else faces +Z. */
export function worldForward(entity, target = new THREE.Vector3()) {
	const vehicle = entity.get('vehicle');
	axisVector(vehicle ? vehicle.props.forward : '+z', target);
	return target.applyQuaternion(worldQuaternion(entity));
}

/** The compass angle of a direction: 0 along +Z, a quarter turn left (towards +X) is +PI/2. Null when it points straight up or down. */
export function headingOf(direction) {
	return Math.hypot(direction.x, direction.z) < 1e-4 ? null : Math.atan2(direction.x, direction.z);
}

export function yawQuaternion(yaw) {
	return new THREE.Quaternion().setFromAxisAngle(UP, yaw);
}

/** Set an entity's object to a world position and rotation (either may be null). */
export function setWorldPose(entity, position, quaternion) {
	const object = entity.object3d;
	const parent = object.parent;
	if (parent) parent.updateWorldMatrix(true, false);
	if (position) {
		object.position.copy(position);
		if (parent) parent.worldToLocal(object.position);
	}
	if (quaternion) {
		object.quaternion.copy(quaternion);
		if (parent) object.quaternion.premultiply(parent.getWorldQuaternion(new THREE.Quaternion()).invert());
	}
	object.updateMatrixWorld(true);
}

/**
 * Put an entity somewhere at rest: a vehicle through its own `reset`, anything
 * else through physics. `pose`: { position: Vector3, yaw?: number, quaternion?: Quaternion };
 * with neither rotation it keeps the way it faces.
 */
export function place(game, entity, pose) {
	const { position } = pose;
	const vehicle = entity.get('vehicle');
	if (vehicle && vehicle.reset) {
		let yaw = pose.yaw;
		if (yaw === undefined || yaw === null) {
			const facing = pose.quaternion ? vector.set(0, 0, 1).applyQuaternion(pose.quaternion) : worldForward(entity, vector);
			yaw = headingOf(facing) ?? 0;
		}
		vehicle.reset(position, yaw);
		return;
	}
	const quaternion = pose.quaternion || (typeof pose.yaw === 'number' ? yawQuaternion(pose.yaw) : null);
	setWorldPose(entity, position, quaternion);
	const { physics } = game;
	if (!physics) return;
	if (physics.teleport) physics.teleport(entity, position, quaternion || worldQuaternion(entity));
	if (physics.setVelocity && entity.has('body')) physics.setVelocity(entity, new THREE.Vector3());
}

/** `[x, y, z]`, or the id of an entity to use the place (and facing) of. */
export function resolvePlace(game, value, context = {}) {
	if (Array.isArray(value)) return { position: new THREE.Vector3().fromArray(value) };
	const entity = resolveTarget(game, value, context);
	if (!entity) return null;
	return { position: worldPosition(entity), quaternion: worldQuaternion(entity) };
}

/** The box around an object's meshes, in the object's own space. Empty when it has none. */
export function localBox(object3d) {
	object3d.updateWorldMatrix(true, true);
	const inverse = object3d.matrixWorld.clone().invert();
	const box = new THREE.Box3();
	const part = new THREE.Box3();
	const toLocal = new THREE.Matrix4();
	object3d.traverse((child) => {
		if (!child.isMesh || !child.geometry) return;
		if (!child.geometry.boundingBox) child.geometry.computeBoundingBox();
		part.copy(child.geometry.boundingBox).applyMatrix4(toLocal.multiplyMatrices(inverse, child.matrixWorld));
		box.union(part);
	});
	return box;
}
