// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { isUnder } from '../core/family.js';
import { eachVertex } from '../physics/geometry.js';

// From the view to the world and back. A place in the view is x right, y up, -1..1 from edge to edge, as `input.pointer` has it.

/** A skinned mesh is measured by about this many of its vertices: enough for its middle. */
const SKIN_POINTS = 400;

const caster = new THREE.Raycaster();
const spot = new THREE.Vector2();
const clip = new THREE.Vector4();
const box = new THREE.Box3();
const part = new THREE.Box3();
const WORLD = new THREE.Matrix4();

const painted = (material) => (Array.isArray(material) ? material.some(painted) : !!material && material.visible !== false);

/** The meshes that are drawn at or under `object`. What is under a hidden object is hidden. */
function drawnMeshes(object, found = []) {
	if (!object.visible) return found;
	if (object.isMesh && !object.isSkyMesh && object.geometry?.attributes.position && painted(object.material)) found.push(object);
	for (const child of object.children) drawnMeshes(child, found);
	return found;
}

function aimCaster(camera, x, y) {
	camera.updateMatrixWorld();
	caster.setFromCamera(spot.set(x, y), camera);
}

/** The line from the eye through a place in the view: `{ origin, direction }`, in the world. */
export function rayAt(camera, x, y) {
	aimCaster(camera, x, y);
	return { origin: caster.ray.origin.clone(), direction: caster.ray.direction.clone() };
}

/** What the caster's line goes through in one mesh, nearest first. */
function hitsOn(mesh) {
	if (!mesh.isSkinnedMesh) return caster.intersectObject(mesh, false);
	// Three.js keeps the bounds of the pose it saw first and looks no further than those; with none it measures the pose of now.
	const { boundingBox, boundingSphere } = mesh;
	mesh.boundingBox = mesh.boundingSphere = null;
	try {
		return caster.intersectObject(mesh, false);
	} finally {
		Object.assign(mesh, { boundingBox, boundingSphere });
	}
}

/**
 * The nearest active entity drawn at a place in the view: `{ entity, point, distance }` or null. It asks the meshes, not the
 * physics, so a target needs no body. A mesh counts as the nearest entity above it; what belongs to no entity is looked through,
 * and so is what `tag` and `exclude` rule out.
 */
export function pickAt(game, camera, { x, y, maxDistance, tag, exclude }) {
	// Something may have moved since the last frame was drawn.
	game.scene.updateMatrixWorld();
	aimCaster(camera, x, y);
	caster.near = camera.near;
	caster.far = Math.min(camera.far, maxDistance ?? Infinity);
	caster.layers.mask = camera.layers.mask;
	const not = new Set([exclude].flat().map((item) => (typeof item === 'string' ? game.find(item) : item)));
	let nearest = null;
	for (const mesh of drawnMeshes(game.scene)) {
		const entity = game.entityOf(mesh);
		if (!entity || !entity.active || not.has(entity) || (tag && !entity.hasTag(tag))) continue;
		const [hit] = hitsOn(mesh);
		if (!hit || (nearest && hit.distance >= nearest.distance)) continue;
		nearest = { entity, point: hit.point, distance: hit.distance };
		caster.far = hit.distance;
	}
	return nearest;
}

/** The middle of what is drawn of an entity, in the world: of its own meshes, or if it has none, of those under it. Its origin when nothing is. */
export function middleOf(entity) {
	const { game, object3d } = entity;
	object3d.updateWorldMatrix(true, true);
	const all = drawnMeshes(object3d);
	const own = all.filter((mesh) => game.entityOf(mesh) === entity);
	box.makeEmpty();
	for (const mesh of own.length ? own : all) {
		if (mesh.isSkinnedMesh) {
			const stride = Math.max(1, Math.floor(mesh.geometry.attributes.position.count / SKIN_POINTS));
			eachVertex([mesh], WORLD, (vertex) => box.expandByPoint(vertex), stride);
			continue;
		}
		const sized = mesh.isInstancedMesh ? mesh : mesh.geometry;
		if (!sized.boundingBox) sized.computeBoundingBox();
		box.union(part.copy(sized.boundingBox).applyMatrix4(mesh.matrixWorld));
	}
	const middle = new THREE.Vector3();
	return box.isEmpty() ? object3d.getWorldPosition(middle) : box.getCenter(middle);
}

/**
 * Where an entity (its middle) or a point of the world is in the view: `{ x, y, visible }`. `visible` is false when it is out of
 * the picture, behind the eye or switched off; it does not say whether something stands in front. Behind the eye, x and y still
 * tell which side it is on.
 */
export function projectOnto(camera, what) {
	const entity = what && what.object3d && !what.destroyed ? what : null;
	if (!entity && !what?.isVector3 && !Array.isArray(what)) return { x: 0, y: 0, visible: false };
	const point = entity ? middleOf(entity) : new THREE.Vector3().fromArray(Array.isArray(what) ? what : what.toArray());
	camera.updateMatrixWorld();
	point.applyMatrix4(camera.matrixWorldInverse);
	const depth = -point.z;
	clip.set(point.x, point.y, point.z, 1).applyMatrix4(camera.projectionMatrix);
	const across = Math.max(Math.abs(clip.w), 1e-6);
	const x = clip.x / across;
	const y = clip.y / across;
	const inView = depth >= camera.near && depth <= camera.far && Math.abs(x) <= 1 && Math.abs(y) <= 1;
	return { x, y, visible: inView && (!entity || entity.active) };
}

/** Whether a pick is of this entity, or of a part of it that is an entity itself. */
export const isPickOf = (pick, entity) => !!pick && !!entity && (pick.entity === entity || isUnder(pick.entity, entity));
