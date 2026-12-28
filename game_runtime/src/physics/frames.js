// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

// A rigid body has a position and a rotation but no scale, so everything here works with an object's world pose with the
// scale left out. Rotations are multiplied up the parent chain rather than read back from the world matrix: a mirrored
// object's matrix splits into a different rotation from the one the object has, and writing that one back would turn it.

const matrix = new THREE.Matrix4();
const rotation = new THREE.Quaternion();
const ONE = new THREE.Vector3(1, 1, 1);

/** A Vector3 from [x, y, z], { x, y, z } or a Vector3. Throws on anything that isn't three finite numbers. */
export function toVector(value, out = new THREE.Vector3()) {
	if (Array.isArray(value)) out.set(value[0], value[1], value[2]);
	else if (value) out.set(value.x, value.y, value.z);
	else out.set(NaN, NaN, NaN);
	if (!Number.isFinite(out.x + out.y + out.z)) throw new Error(`Expected a position or vector of three numbers, got ${JSON.stringify(value)}`);
	return out;
}

/** A unit Quaternion from [x, y, z, w], { x, y, z, w } or a Quaternion. */
export function toQuaternion(value, out = new THREE.Quaternion()) {
	if (Array.isArray(value)) out.set(value[0], value[1], value[2], value[3]);
	else if (value) out.set(value.x, value.y, value.z, value.w);
	else out.set(NaN, NaN, NaN, NaN);
	if (!Number.isFinite(out.x + out.y + out.z + out.w)) throw new Error(`Expected a rotation quaternion of four numbers, got ${JSON.stringify(value)}`);
	return out.normalize();
}

/** The object's rotation in the world, scale ignored. */
export function worldRotation(object, out) {
	out.copy(object.quaternion);
	for (let parent = object.parent; parent; parent = parent.parent) out.premultiply(parent.quaternion);
	return out;
}

/** The object's place and rotation in the world, scale ignored. */
export function worldPose(object, position, quaternion) {
	object.updateWorldMatrix(true, false);
	position.setFromMatrixPosition(object.matrixWorld);
	worldRotation(object, quaternion);
}

/** Throw if an entity isn't anywhere: Rapier takes a NaN without a word, and the thing is gone. */
export function checkPose(entity) {
	entity.object3d.updateWorldMatrix(true, false);
	if (entity.object3d.matrixWorld.elements.every(Number.isFinite)) return;
	throw new Error(`"${entity.id}" has a transform with something in it that isn't a number: position is [x, y, z] in metres and rotation a quaternion [x, y, z, w]`);
}

/** Put the object somewhere in the world by writing its local position and rotation. */
export function writeWorldPose(object, position, quaternion) {
	const parent = object.parent;
	if (!parent || (parent.isScene && !parent.parent)) {
		object.position.copy(position);
		object.quaternion.copy(quaternion);
		return;
	}
	parent.updateWorldMatrix(true, false);
	object.position.copy(position).applyMatrix4(matrix.copy(parent.matrixWorld).invert());
	worldRotation(parent, rotation).invert();
	object.quaternion.copy(quaternion).premultiply(rotation);
}

/** World space -> the scale-free frame at `position` and `quaternion`. */
export function frameInverse(position, quaternion, out = new THREE.Matrix4()) {
	return out.compose(position, quaternion, ONE).invert();
}

/** How deep an object is, so that a parent's body is written before its children's. */
export function depthOf(object) {
	let depth = 0;
	for (let parent = object.parent; parent; parent = parent.parent) depth += 1;
	return depth;
}
