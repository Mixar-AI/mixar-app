// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { boundsOf, cloudOf, ownMeshes, trianglesOf } from './geometry.js';

/**
 * Collision groups: 16 bits of what a collider is, 16 of what it meets. Solids and sensors meet everything. A PROBE is a
 * volume only sensors notice: a car's, reaching down to the road, so that it picks up a coin lying between its wheels.
 */
export const GROUPS = {
	SOLID: 0x0001ffff,
	SENSOR: 0x0002ffff,
	PROBE: 0x00040002,
	/** For queries that ask what is solid: everything but sensors and probes. */
	QUERY_SOLID: 0xfffffff9 >>> 0,
	/** And sensors too. */
	QUERY_ALL: 0xfffffffb >>> 0,
};

const THIN = 0.005;
const THICK = 0.1; // m either side of its middle that a sensor reaches at least
const vec = (v) => ({ x: v.x, y: v.y, z: v.z });
const quat = (q) => ({ x: q.x, y: q.y, z: q.z, w: q.w });

function boxDesc(R, centre, size) {
	return R.ColliderDesc.cuboid(Math.max(size.x / 2, THIN), Math.max(size.y / 2, THIN), Math.max(size.z / 2, THIN)).setTranslation(centre.x, centre.y, centre.z);
}

const TURNS = {
	x: new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), Math.PI / 2),
	y: new THREE.Quaternion(),
	z: new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI / 2),
};
const OTHERS = { x: ['y', 'z'], y: ['x', 'z'], z: ['x', 'y'] };

/** A capsule or cylinder round a box: standing along the axis whose two other sides match best (a wheel lies on its side). */
function roundDesc(R, shape, centre, size) {
	const axes = ['y', 'x', 'z'];
	const mismatch = (axis) => Math.abs(size[OTHERS[axis][0]] - size[OTHERS[axis][1]]) / Math.max(size.x, size.y, size.z, 1e-6);
	const axis = shape === 'capsule'
		? axes.reduce((best, a) => (size[a] > size[best] * 1.01 ? a : best))
		: axes.reduce((best, a) => (mismatch(a) < mismatch(best) - 0.02 ? a : best));
	const radius = Math.max(size[OTHERS[axis][0]], size[OTHERS[axis][1]]) / 2;
	const half = size[axis] / 2;
	const desc = shape === 'capsule' ? R.ColliderDesc.capsule(Math.max(half - radius, 0.001), Math.max(radius, THIN)) : R.ColliderDesc.cylinder(Math.max(half, THIN), Math.max(radius, THIN));
	return desc.setTranslation(centre.x, centre.y, centre.z).setRotation(quat(TURNS[axis]));
}

const position = new THREE.Vector3();
const rotation = new THREE.Quaternion();
const scale = new THREE.Vector3();
const near = (a, b) => Math.abs(a - b) <= 0.01 * Math.max(Math.abs(a), Math.abs(b), 1e-6);

function primitiveOf(mesh) {
	const spec = mesh.userData && mesh.userData.primitive;
	return spec && typeof spec.shape === 'string' && Array.isArray(spec.size) && !mesh.isInstancedMesh ? spec : null;
}

/** The exact collider of a mesh `makePrimitive` made, or null when its scale has turned it into something else. */
function primitiveDesc(R, mesh, spec, inverse, sensor) {
	const matrix = new THREE.Matrix4().multiplyMatrices(inverse, mesh.matrixWorld);
	matrix.decompose(position, rotation, scale);
	const rebuilt = new THREE.Matrix4().compose(position, rotation, scale);
	const largest = matrix.getMaxScaleOnAxis();
	if (matrix.elements.some((value, i) => i < 12 && Math.abs(value - rebuilt.elements[i]) > 1e-3 * largest)) return null; // Sheared
	const sx = Math.abs(scale.x);
	const sy = Math.abs(scale.y);
	const sz = Math.abs(scale.z);
	const { size, radius, height } = spec;
	const place = (desc) => desc.setTranslation(position.x, position.y, position.z).setRotation(quat(rotation));
	switch (spec.shape) {
		case 'box':
			return place(R.ColliderDesc.cuboid(Math.max((size[0] * sx) / 2, THIN), Math.max((size[1] * sy) / 2, THIN), Math.max((size[2] * sz) / 2, THIN)));
		case 'sphere':
			return near(sx, sy) && near(sy, sz) ? place(R.ColliderDesc.ball(radius * sx)) : null;
		case 'cylinder':
			return near(sx, sz) ? place(R.ColliderDesc.cylinder((height * sy) / 2, radius * sx)) : null;
		case 'cone':
			return near(sx, sz) && scale.y > 0 && matrix.determinant() > 0 ? place(R.ColliderDesc.cone((height * sy) / 2, radius * sx)) : null;
		case 'capsule':
			return near(sx, sy) && near(sy, sz) ? place(R.ColliderDesc.capsule((Math.max(height - 2 * radius, 0.001) * sy) / 2, radius * sx)) : null;
		case 'plane': {
			// A slab under the surface rather than a sheet: nothing gets through it, and its top is exactly the plane. What
			// crosses a sensor is above it as much as below, so that one is the sheet, for `thicken` to give its thickness.
			const x = size[0] * sx;
			const z = (size[2] ?? size[1]) * sz;
			const deep = sensor ? 0 : Math.min(1, Math.max(0.05, 0.02 * Math.max(x, z)));
			position.addScaledVector(new THREE.Vector3(0, 1, 0).applyQuaternion(rotation), -deep / 2);
			return place(R.ColliderDesc.cuboid(x / 2, deep / 2, z / 2));
		}
		default:
			return null;
	}
}

/**
 * A mesh as the ground sees it. Rapier's plain trimesh catches a sliding box on the edges between its triangles;
 * FIX_INTERNAL_EDGES cures that but makes every triangle one-sided, and a floor whose normals happen to face down would let
 * everything through. So it's built twice, once wound each way: whichever faces what touches it does the work, and the other
 * does nothing.
 */
function meshDescs(R, meshes, inverse) {
	const { vertices, indices } = trianglesOf(meshes, inverse);
	if (indices.length < 3 || !vertices.every(Number.isFinite)) return [];
	const back = new Uint32Array(indices.length);
	for (let i = 0; i < indices.length; i += 3) {
		back[i] = indices[i];
		back[i + 1] = indices[i + 2];
		back[i + 2] = indices[i + 1];
	}
	const flags = R.TriMeshFlags.FIX_INTERNAL_EDGES;
	return [R.ColliderDesc.trimesh(vertices, indices, flags), R.ColliderDesc.trimesh(vertices, back, flags)];
}

function hullDesc(R, meshes, inverse, sensor) {
	const box = boundsOf(meshes, inverse);
	if (!box) return null;
	const size = box.getSize(new THREE.Vector3());
	// A flat hull has no volume, so no mass and nothing to stand on. A sensor's gets some from `thicken`.
	if (!sensor && Math.min(size.x, size.y, size.z) < 2 * THIN) return boxDesc(R, box.getCenter(new THREE.Vector3()), size);
	const desc = R.ColliderDesc.convexHull(cloudOf(meshes, inverse));
	if (desc) desc.fallback = () => boxDesc(R, box.getCenter(new THREE.Vector3()), size);
	return desc;
}

/** The size a prop asks for, in world metres: `size`, or a box round `radius` and `height`. Null when neither is given. */
function askedSize(props) {
	if (props.size) return Array.isArray(props.size) ? new THREE.Vector3().fromArray(props.size) : new THREE.Vector3().setScalar(Number(props.size) || 1);
	if (!props.radius) return null;
	return new THREE.Vector3(props.radius * 2, props.height || props.radius * 2, props.radius * 2);
}

/**
 * The colliders for an entity's body, in the frame `inverse` leads to (the body's own, at its place and rotation, no scale).
 *
 * @param {object} props The `body` component's: { type, collider, size, radius, height, sensor }.
 * @param {number} [margin] Metres added on every side of a fitted sensor.
 * @returns {{ descs: ColliderDesc[], warning: string | null }}
 */
export function describeColliders(R, entity, props, inverse, margin = 0) {
	const { type = 'static', sensor = false } = props;
	const meshes = ownMeshes(entity);
	const asked = askedSize(props);
	let kind = props.collider || 'auto';
	let warning = null;
	if (kind === 'none') return { descs: [], warning };
	if (kind === 'mesh' && type === 'dynamic') {
		warning = `"${entity.id}": a dynamic body can't use a "mesh" collider, so it has a "hull"`;
		kind = 'hull';
	}

	if (kind === 'auto') {
		if (meshes.length === 0 || (asked && !meshes.some(primitiveOf))) kind = 'box';
		else if (sensor && !meshes.every(primitiveOf)) kind = 'box'; // A mesh is hollow: something right inside it would touch nothing
		else {
			const rest = [];
			const descs = [];
			for (const mesh of meshes) {
				const spec = primitiveOf(mesh);
				const desc = spec && primitiveDesc(R, mesh, spec, inverse, sensor);
				if (desc) descs.push(desc);
				else rest.push(mesh);
			}
			if (rest.length && (type === 'dynamic' || sensor)) descs.push(hullDesc(R, rest, inverse, sensor));
			else if (rest.length) descs.push(...meshDescs(R, rest, inverse));
			return { descs: descs.filter(Boolean), warning };
		}
	}
	if (kind === 'mesh' && !sensor && meshes.length) return { descs: meshDescs(R, meshes, inverse), warning };
	if ((kind === 'hull' || kind === 'mesh') && meshes.length) return { descs: [hullDesc(R, meshes, inverse, sensor)].filter(Boolean), warning };

	// A shape of the size asked for, or fitted to the meshes, or a metre cube on an empty.
	const box = boundsOf(meshes, inverse);
	const centre = box ? box.getCenter(new THREE.Vector3()) : new THREE.Vector3();
	const size = asked || (box ? box.getSize(new THREE.Vector3()).addScalar(margin * 2) : new THREE.Vector3(1, 1, 1));
	if (!box && !asked && !sensor) warning = `"${entity.id}" has a solid body but no mesh and no "size": it is a 1 m box`;
	if (kind === 'sphere') {
		const radius = props.radius || Math.max(size.x, size.y, size.z) / 2;
		return { descs: [R.ColliderDesc.ball(Math.max(radius, THIN)).setTranslation(centre.x, centre.y, centre.z)], warning };
	}
	if (kind === 'capsule' || kind === 'cylinder') {
		if (!props.radius) return { descs: [roundDesc(R, kind, centre, size)], warning };
		const half = (props.height || size.y) / 2;
		const desc = kind === 'capsule' ? R.ColliderDesc.capsule(Math.max(half - props.radius, 0.001), props.radius) : R.ColliderDesc.cylinder(half, props.radius);
		return { descs: [desc.setTranslation(centre.x, centre.y, centre.z)], warning };
	}
	return { descs: [boxDesc(R, centre, size)], warning };
}

/**
 * Make a sensor at least 2 × THICK along each of its own axes, by growing it evenly about its middle; one that is already
 * keeps its size. People draw a pad flat on the floor, and what walks or drives over it has to go through it, not past it.
 */
export function thicken(R, desc) {
	const { shape, fallback } = desc;
	const T = R.ShapeType;
	if (fallback) desc.fallback = () => thicken(R, fallback());
	if (shape.type === T.Cuboid) {
		const { x, y, z } = shape.halfExtents;
		shape.halfExtents = { x: Math.max(x, THICK), y: Math.max(y, THICK), z: Math.max(z, THICK) };
	} else if (shape.type === T.ConvexPolyhedron) {
		for (const axis of [0, 1, 2]) shape.vertices = spread(shape.vertices, axis);
	} else {
		shape.radius = Math.max(shape.radius, THICK);
		if (shape.type !== T.Capsule && shape.type !== T.Ball) shape.halfHeight = Math.max(shape.halfHeight, THICK);
	}
	return desc;
}

/** The corners of a hull, doubled and moved apart along an axis it is thin on. */
function spread(points, axis) {
	let low = Infinity;
	let high = -Infinity;
	for (let i = axis; i < points.length; i += 3) {
		low = Math.min(low, points[i]);
		high = Math.max(high, points[i]);
	}
	const lack = THICK - (high - low) / 2;
	if (!(lack > 0)) return points;
	const both = new Float32Array(points.length * 2);
	both.set(points);
	both.set(points, points.length);
	for (let i = axis; i < both.length; i += 3) both[i] += i < points.length ? -lack : lack;
	return both;
}

/** Put a described collider on a body. A hull Rapier can't build becomes its fallback box, and `desc` then says where that is. */
export function createCollider(world, desc, rigid) {
	try {
		return world.createCollider(desc, rigid);
	} catch (error) {
		if (!desc.fallback) throw error;
		const box = desc.fallback();
		for (const key of ['density', 'friction', 'restitution', 'isSensor', 'collisionGroups', 'activeEvents', 'activeCollisionTypes']) box[key] = desc[key];
		desc.translation = box.translation;
		return world.createCollider(box, rigid);
	}
}

export { vec, quat };
