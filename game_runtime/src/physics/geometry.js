// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

// Reading an entity's meshes as points and triangles in a given frame. Positions are always read through getX/getY/getZ, so
// quantised, interleaved and Draco-decoded attributes all work.

const vertex = new THREE.Vector3();
const instance = new THREE.Matrix4();

/**
 * The meshes that are this entity's own: everything under its object, except what belongs to a child entity that has
 * components of its own (a coin parented to a platform is not part of the platform).
 */
export function ownMeshes(entity) {
	const meshes = [];
	const walk = (object) => {
		if (object !== entity.object3d) {
			const owner = entity.game.entityOf(object);
			if (owner && owner !== entity && owner.components.size > 0) return;
		}
		if (object.isMesh && object.geometry && object.geometry.attributes.position) meshes.push(object);
		for (const child of object.children) walk(child);
	};
	if (entity.object3d) {
		entity.object3d.updateWorldMatrix(true, true);
		walk(entity.object3d);
	}
	return meshes;
}

/** Every placement of a mesh in the frame `inverse` leads to: one, or one per instance. */
function placements(mesh, inverse) {
	const matrix = new THREE.Matrix4().multiplyMatrices(inverse, mesh.matrixWorld);
	if (!mesh.isInstancedMesh) return [matrix];
	const list = [];
	for (let i = 0; i < mesh.count; i++) {
		mesh.getMatrixAt(i, instance);
		list.push(new THREE.Matrix4().multiplyMatrices(matrix, instance));
	}
	return list;
}

function readVertex(mesh, i) {
	// A skinned mesh's vertices are where its bones put them, not where the geometry has them.
	if (mesh.isSkinnedMesh) return mesh.getVertexPosition(i, vertex);
	const position = mesh.geometry.attributes.position;
	return vertex.set(position.getX(i), position.getY(i), position.getZ(i));
}

/** Call `fn(vector)` for every `stride`th vertex. The vector is reused: copy it to keep it. */
export function eachVertex(meshes, inverse, fn, stride = 1) {
	for (const mesh of meshes) {
		const count = mesh.geometry.attributes.position.count;
		for (const matrix of placements(mesh, inverse)) {
			for (let i = 0; i < count; i += stride) fn(readVertex(mesh, i).applyMatrix4(matrix));
		}
	}
}

export function vertexCount(meshes) {
	return meshes.reduce((sum, mesh) => sum + mesh.geometry.attributes.position.count * (mesh.isInstancedMesh ? mesh.count : 1), 0);
}

/** The meshes' bounding box in the frame (not a world-aligned box, which grows as an object turns). Null with no vertices. */
export function boundsOf(meshes, inverse) {
	const box = new THREE.Box3();
	eachVertex(meshes, inverse, (v) => {
		if (Number.isFinite(v.x + v.y + v.z)) box.expandByPoint(v);
	});
	return box.isEmpty() ? null : box;
}

/** All the meshes' triangles as one list: `{ vertices: Float32Array, indices: Uint32Array }`, wound as they're drawn. */
export function trianglesOf(meshes, inverse) {
	let vertices = 0;
	let indices = 0;
	for (const { geometry, isInstancedMesh, count } of meshes) {
		const copies = isInstancedMesh ? count : 1;
		const points = geometry.attributes.position.count;
		vertices += points * copies;
		indices += Math.floor((geometry.index ? geometry.index.count : points) / 3) * 3 * copies;
	}
	const out = { vertices: new Float32Array(vertices * 3), indices: new Uint32Array(indices) };
	let base = 0;
	let at = 0;
	for (const mesh of meshes) {
		const { index, attributes } = mesh.geometry;
		const points = attributes.position.count;
		const corners = Math.floor((index ? index.count : points) / 3) * 3;
		for (const matrix of placements(mesh, inverse)) {
			for (let i = 0; i < points; i++) readVertex(mesh, i).applyMatrix4(matrix).toArray(out.vertices, (base + i) * 3);
			const mirrored = matrix.determinant() < 0;
			for (let i = 0; i < corners; i += 3) {
				const a = index ? index.getX(i) : i;
				const b = index ? index.getX(i + 1) : i + 1;
				const c = index ? index.getX(i + 2) : i + 2;
				out.indices[at] = base + a;
				out.indices[at + 1] = base + (mirrored ? c : b);
				out.indices[at + 2] = base + (mirrored ? b : c);
				at += 3;
			}
			base += points;
		}
	}
	return out;
}

const SPREAD = [];
for (let x = -1; x <= 1; x++) for (let y = -1; y <= 1; y++) for (let z = -1; z <= 1; z++) if (x || y || z) SPREAD.push(new THREE.Vector3(x, y, z).normalize());

/**
 * At most about `limit` points that keep the meshes' outline: every nth vertex, plus the furthest one in each of 26
 * directions so that thinning a dense mesh never cuts off a corner.
 */
export function cloudOf(meshes, inverse, limit = 3000) {
	const total = vertexCount(meshes);
	const stride = Math.max(1, Math.ceil(total / limit));
	const points = [];
	const furthest = SPREAD.map(() => ({ reach: -Infinity, point: new THREE.Vector3() }));
	let i = 0;
	eachVertex(meshes, inverse, (v) => {
		if (!Number.isFinite(v.x + v.y + v.z)) return;
		if (i++ % stride === 0) points.push(v.x, v.y, v.z);
		if (stride === 1) return;
		for (let k = 0; k < SPREAD.length; k++) {
			const reach = v.dot(SPREAD[k]);
			if (reach > furthest[k].reach) {
				furthest[k].reach = reach;
				furthest[k].point.copy(v);
			}
		}
	});
	if (stride > 1) for (const { point } of furthest) points.push(point.x, point.y, point.z);
	return new Float32Array(points);
}
