// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

/**
 * The three.js object for a manifest entity. In order:
 *   1. `def.node`: the scene node of that name, looked up through `game.platform.nodes`
 *      (a Map of the glTF's own, unsanitised node names -> Object3D, filled by the loader);
 *   2. `def.primitive`: a mesh made here (a ground plane, a wall, a marker);
 *   3. otherwise an empty Object3D (a spawn point, a trigger volume).
 * Node-less objects take `def.transform` and go under `def.parent`'s object, or the scene.
 */
export function defaultResolveNode(def, game) {
	if (def.node) {
		const nodes = game.platform && game.platform.nodes;
		return (nodes && nodes.get(def.node)) || null;
	}
	const parent = def.parent ? game.entities.get(def.parent) : null;
	if (def.parent && !parent) throw new Error(`Entity "${def.id}" is left out: its parent "${def.parent}" could not be made, or is listed after it`);
	const object = def.primitive ? makePrimitive(def.primitive) : new THREE.Object3D();
	object.name = def.id;
	applyTransform(object, def.transform);
	const root = parent ? parent.object3d : game.scene;
	if (root) root.add(object);
	return object;
}

/** `transform`: { position: [x,y,z], rotation: [x,y,z,w] quaternion, scale: [x,y,z] | number }, glTF space (Y up, metres). */
export function applyTransform(object, transform) {
	if (!transform) return object;
	if (transform.position) object.position.fromArray(transform.position);
	if (transform.rotation) object.quaternion.fromArray(transform.rotation).normalize();
	if (typeof transform.scale === 'number') object.scale.setScalar(transform.scale);
	else if (transform.scale) object.scale.fromArray(transform.scale);
	object.updateMatrixWorld(true);
	return object;
}

/**
 * `primitive`: { shape: box|sphere|cylinder|capsule|cone|plane, size: [x,y,z], radius, height,
 *                color: "#rrggbb", roughness, metalness, emissive: "#rrggbb", visible: true }.
 * Cylinders, capsules and cones stand along Y; a plane lies flat with +Y up and uses size x and z.
 */
export function makePrimitive(spec) {
	const size = spec.size || [1, 1, 1];
	const radius = spec.radius ?? 0.5;
	const height = spec.height ?? 1;
	let geometry;
	switch (spec.shape) {
		case 'sphere':
			geometry = new THREE.SphereGeometry(radius, 24, 16);
			break;
		case 'cylinder':
			geometry = new THREE.CylinderGeometry(radius, radius, height, 24);
			break;
		case 'capsule':
			geometry = new THREE.CapsuleGeometry(radius, Math.max(height - 2 * radius, 0.001), 8, 16);
			break;
		case 'cone':
			geometry = new THREE.ConeGeometry(radius, height, 24);
			break;
		case 'plane':
			geometry = new THREE.PlaneGeometry(size[0], size[2] ?? size[1]).rotateX(-Math.PI / 2);
			break;
		case 'box':
		default:
			geometry = new THREE.BoxGeometry(size[0], size[1], size[2]);
	}
	const material = new THREE.MeshStandardMaterial({
		color: new THREE.Color(spec.color || '#9aa0a6'),
		roughness: spec.roughness ?? 0.8,
		metalness: spec.metalness ?? 0,
	});
	if (spec.emissive) material.emissive = new THREE.Color(spec.emissive);
	const mesh = new THREE.Mesh(geometry, material);
	mesh.visible = spec.visible !== false;
	mesh.castShadow = mesh.receiveShadow = true;
	// What the physics package sizes an "auto" collider from, with no need to read the geometry back.
	mesh.userData.primitive = { shape: spec.shape || 'box', size: [...size], radius, height };
	return mesh;
}
