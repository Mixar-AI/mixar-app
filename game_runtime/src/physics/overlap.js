// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

/**
 * Do two convex shapes overlap?
 *
 * Rapier answers that for a capsule, a cylinder or a hull with GJK in 32-bit numbers, and at some poses it says no to shapes
 * that are 20 cm into each other: a person standing still in the middle of a wide, flat sensor is one. All its queries share
 * the fault, so asking it again doesn't help. This is GJK in 64-bit numbers that only ever answers from proof: "no" when it
 * has found a plane between the two, "yes" when it has found a point they share.
 */

const ENOUGH = 1e-9; // m: closer than this is touching, and flatter than this is flat
const TURNS = 48; // Flat shapes need under ten; round ones at a graze come a little closer each time

const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const minus = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const along = (a, d, t) => [a[0] + d[0] * t, a[1] + d[1] * t, a[2] + d[2] * t];
const side = (value, size) => (value < 0 ? -size : size);

/**
 * A collider as a core and a `margin` round it: a ball is a point, a capsule a line. `far(d)` is the core's farthest point
 * along `d`, in the collider's own frame. Null for the rest: a mesh isn't convex, and a car's probe holds its rounded box.
 */
function solidOf(R, collider) {
	const { shape } = collider;
	const { halfHeight: half, radius } = shape;
	const T = R.ShapeType;
	switch (shape.type) {
		case T.Ball:
			return { margin: radius, size: 0, far: () => [0, 0, 0] };
		case T.Capsule:
			return { margin: radius, size: half, far: (d) => [0, side(d[1], half), 0] };
		case T.Cuboid: {
			const { x, y, z } = shape.halfExtents;
			return { margin: 0, size: Math.hypot(x, y, z), far: (d) => [side(d[0], x), side(d[1], y), side(d[2], z)] };
		}
		case T.Cylinder:
		case T.Cone: {
			const cone = shape.type === T.Cone;
			const far = (d) => {
				const out = Math.hypot(d[0], d[2]);
				if (cone && d[1] * half * 2 > out * radius) return [0, half, 0];
				const k = out > 0 ? radius / out : 0;
				return [d[0] * k, cone ? -half : side(d[1], half), d[2] * k];
			};
			return { margin: 0, size: Math.hypot(half, radius), far };
		}
		case T.ConvexPolyhedron: {
			const points = shape.vertices;
			let size = 0;
			for (let i = 0; i < points.length; i += 3) size = Math.max(size, Math.hypot(points[i], points[i + 1], points[i + 2]));
			const far = (d) => {
				let best = 0;
				let most = -Infinity;
				for (let i = 0; i < points.length; i += 3) {
					const reach = points[i] * d[0] + points[i + 1] * d[1] + points[i + 2] * d[2];
					if (reach > most) [most, best] = [reach, i];
				}
				return [points[best], points[best + 1], points[best + 2]];
			};
			return { margin: 0, size, far };
		}
		default:
			return null;
	}
}

/** A record's colliders as `{ sensors, solids, reach }`: solids are what sensors notice, reach how far any goes from its origin. */
export function outlineOf(R, world, parts, record) {
	const outline = { sensors: [], solids: [], reach: 0 };
	for (const handle of record.handles) {
		const collider = world.getCollider(handle);
		const solid = collider && solidOf(R, collider);
		if (!solid) continue;
		const { sensor, position: p, rotation: q } = parts.get(handle);
		solid.position = new THREE.Vector3(p.x, p.y, p.z);
		solid.quaternion = new THREE.Quaternion(q.x, q.y, q.z, q.w);
		outline.reach = Math.max(outline.reach, solid.position.length() + solid.size + solid.margin);
		(sensor ? outline.sensors : outline.solids).push(solid);
	}
	return outline;
}

const matrix = new THREE.Matrix4();
const turn = new THREE.Quaternion();
const place = new THREE.Vector3();
const ONE = new THREE.Vector3(1, 1, 1);

/** `far` for a solid on a body at `pose`, in the world. */
function placed(solid, pose) {
	place.copy(solid.position).applyQuaternion(pose.quaternion).add(pose.position);
	const m = matrix.compose(place, turn.copy(pose.quaternion).multiply(solid.quaternion).normalize(), ONE).elements.slice();
	return (d) => {
		const p = solid.far([m[0] * d[0] + m[1] * d[1] + m[2] * d[2], m[4] * d[0] + m[5] * d[1] + m[6] * d[2], m[8] * d[0] + m[9] * d[1] + m[10] * d[2]]);
		return [m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12], m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13], m[2] * p[0] + m[6] * p[1] + m[10] * p[2] + m[14]];
	};
}

/** Are the two within `slack` metres of each other? Poses are `{ position, quaternion }` of the bodies they're on. */
export function overlaps(a, poseA, b, poseB, slack = 0) {
	const margin = Math.max(a.margin + b.margin + slack, ENOUGH);
	const farA = placed(a, poseA);
	const farB = placed(b, poseB);
	// Every point of one less every point of the other is a convex shape too, and holds the origin when they share a point.
	const far = (d) => minus(farA(d), farB([-d[0], -d[1], -d[2]]));
	let found = { at: far([0, 1, 0]), points: null };
	found.points = [found.at];
	for (let i = 0; i < TURNS; i++) {
		const { at, points } = found;
		const distance = Math.sqrt(dot(at, at));
		if (distance <= margin) return true;
		const next = far([-at[0], -at[1], -at[2]]);
		const least = dot(at, next) / distance; // All of it is at least this far out along `at`
		if (least > margin || distance - least < ENOUGH) return false;
		found = nearest([...points, next]);
	}
	return false;
}

/** The point of a simplex nearest the origin, and the corners it lies between. */
function nearest(points) {
	if (points.length === 2) return onLine(...points);
	if (points.length === 3) return onTriangle(...points);
	const [a, b, c, d] = points;
	if (behind(a, b, c, d) && behind(a, b, d, c) && behind(a, c, d, b) && behind(b, c, d, a)) return { at: [0, 0, 0], points };
	return closer(closer(onTriangle(a, b, c), onTriangle(a, b, d)), closer(onTriangle(a, c, d), onTriangle(b, c, d)));
}

const closer = (one, two) => (dot(two.at, two.at) < dot(one.at, one.at) ? two : one);

/** Is the origin on the same side of the triangle as `top`? No when the four are flat: then the triangles have the answer. */
function behind(a, b, c, top) {
	const normal = cross(minus(b, a), minus(c, a));
	const height = dot(normal, minus(top, a));
	return Math.abs(height) > ENOUGH * Math.sqrt(dot(normal, normal)) && height * -dot(normal, a) >= 0;
}

function onLine(a, b) {
	const way = minus(b, a);
	const t = -dot(a, way) / dot(way, way);
	if (!(t > 0)) return { at: a, points: [a] };
	return t < 1 ? { at: along(a, way, t), points: [a, b] } : { at: b, points: [b] };
}

function onTriangle(a, b, c) {
	const normal = cross(minus(b, a), minus(c, a));
	const size = dot(normal, normal);
	if (size > 0 && dot(normal, cross(b, c)) >= 0 && dot(normal, cross(c, a)) >= 0 && dot(normal, cross(a, b)) >= 0) {
		return { at: along([0, 0, 0], normal, dot(normal, a) / size), points: [a, b, c] };
	}
	return closer(closer(onLine(a, b), onLine(b, c)), onLine(a, c));
}
