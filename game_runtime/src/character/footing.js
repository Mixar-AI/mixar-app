// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { GROUPS } from '../physics/colliders.js';

const DOWN = { x: 0, y: -1, z: 0 };
const CLOSE = 0.03; // m: near enough to the ground to be on it
const OVER = 0.05; // m past a step's edge to look for its top
const EXACT = 1e-4;
const STEEPEST = 0.3; // How far up from level the edge of a step can press on the round foot that's rolling over it, as a normal's y

const normal = new THREE.Vector3();

/**
 * Where a character's feet really are.
 *
 * Rapier's character controller finds its way with shape casts. They come out some millimetres wrong, more so against big
 * faces, and against ground made of triangles hundreds of metres across they can miss it altogether: the capsule bobs, sinks,
 * or snaps to a floor that isn't there. Rays and nearest points are exact at any size. So the controller does walls, sliding
 * and pushing, and this has the last word on the ground, on steps, and on not being inside anything.
 *
 * Its foot is a ball of `reach` metres (the capsule's radius and the skin round it) that rests on what's under it.
 */
export class Footing {
	/**
	 * `half` and `radius` are the capsule's. `slack` is how much of the `skin` the controller lets a wall into. `step` is the
	 * highest step in metres, `flattest` the y of the steepest walkable normal.
	 */
	constructor(physics, rigid, { half, radius, skin, slack, step, flattest }) {
		this.physics = physics;
		this.rigid = rigid;
		this.radius = radius;
		this.reach = radius + skin;
		this.slack = slack;
		this.step = step;
		this.flattest = flattest;
		this.middle = half + this.reach; // The capsule's middle above its feet
		this.body = new physics.RAPIER.Capsule(half, radius * 0.95);
		/** The way out of the step it has a foot on, while its middle isn't over it yet. */
		this.ledge = null;
	}

	/**
	 * `feet` (changed in place) as they are at the end of a step that began at the height `before`. Returns the record it
	 * stands on, or null in the air.
	 */
	settle(feet, before, { grounded, rising }) {
		let floor = null;
		let lowered = 0;
		if (rising) this.ledge = null;
		else {
			const top = Math.max(before, feet.y) + this.reach;
			floor = this.look(feet.x, top, feet.z, top - feet.y + (grounded ? Math.max(this.step, CLOSE) : CLOSE));
			if (this.ledge && !(floor && floor.y > feet.y - CLOSE)) {
				const held = this.beyond(feet, this.ledge, 2 * CLOSE);
				if (held && Math.abs(held.y - feet.y) < CLOSE) floor = held;
				else this.ledge = null;
			} else this.ledge = null;
			if (floor) {
				lowered = Math.max(0, feet.y - floor.y);
				feet.y = floor.y;
			}
		}

		// The lowest it could be. Now out of whatever that leaves it in: up off the ground, sideways out of a wall.
		const { world } = this.physics;
		for (let i = 0; i < 5; i++) {
			const centre = { x: feet.x, y: feet.y + this.reach, z: feet.z };
			const near = world.projectPoint(centre, false, undefined, GROUPS.QUERY_SOLID, undefined, this.rigid);
			if (!near || near.isInside) break;
			normal.set(centre.x - near.point.x, centre.y - near.point.y, centre.z - near.point.z);
			const distance = normal.length();
			if (distance < EXACT) break;
			normal.divideScalar(distance);
			const { record } = this.physics.partOf(near.collider);
			const depth = this.reach - distance;
			const walkable = normal.y >= this.flattest;
			// Nothing right under its middle, but something it can rest the side of its foot on: the edge of a ledge.
			const resting = !floor && !rising && walkable && depth > -CLOSE;
			if (resting) floor = { record };
			else if (depth < EXACT) break;
			// To where the ball touches that point. On a slope the nearest point moves as it goes; a few rounds find it.
			const aside = distance * Math.hypot(normal.x, normal.z);
			const above = Math.sqrt(Math.max(0, this.reach ** 2 - aside ** 2));
			const up = above - distance * normal.y;
			// Coming down a step it rolls over the edge, however steep that is, until the ground below takes over.
			if (walkable || (up < lowered + EXACT && above > STEEPEST * this.reach)) {
				feet.y += up;
				lowered -= up;
				continue;
			}
			const inside = depth - this.slack;
			if (inside < EXACT || record.type === 'dynamic') break; // The solver keeps dynamic bodies off it
			const flat = floor ? Math.hypot(normal.x, normal.z) : 0;
			if (flat > STEEPEST) {
				feet.x += (normal.x / flat) * (inside / flat);
				feet.z += (normal.z / flat) * (inside / flat);
			} else feet.addScaledVector(normal, inside);
		}
		return floor && floor.record;
	}

	/** Up onto a step that's in its way, if it's low enough and there's room. `out` points away from the step, level and 1 long. */
	climb(feet, out) {
		if (this.step <= 0) return null;
		const top = this.beyond(feet, out, this.step + CLOSE);
		if (!top || top.record.type === 'dynamic') return null;
		const rise = top.y - feet.y;
		if (rise < 0.01 || rise > this.step + 0.002) return null;
		if (!this.fits(feet.x, top.y, feet.z) || !this.fits(feet.x - out.x * 2 * OVER, top.y, feet.z - out.z * 2 * OVER)) return null;
		feet.y = top.y;
		this.ledge = { x: out.x, z: out.z };
		return top.record;
	}

	/** The surface just past the edge it's against, from `up` above its feet to `up` below. */
	beyond(feet, out, up) {
		const far = this.reach + OVER;
		return this.look(feet.x - out.x * far, feet.y + up, feet.z - out.z * far, up * 2);
	}

	/** The walkable surface under a point, `{ y, record }`, or null. */
	look(x, y, z, distance) {
		const { world, RAPIER } = this.physics;
		const hit = world.castRayAndGetNormal(new RAPIER.Ray({ x, y, z }, DOWN), distance, true, undefined, GROUPS.QUERY_SOLID, undefined, this.rigid);
		// At no distance at all, the point is inside something.
		if (!hit || hit.timeOfImpact < EXACT || hit.normal.y < this.flattest) return null;
		return { y: y - hit.timeOfImpact, record: this.physics.partOf(hit.collider).record };
	}

	/** Is there room for it to stand here? */
	fits(x, y, z) {
		const { world } = this.physics;
		return !world.intersectionWithShape({ x, y: y + this.middle, z }, { x: 0, y: 0, z: 0, w: 1 }, this.body, undefined, GROUPS.QUERY_SOLID, undefined, this.rigid);
	}
}
