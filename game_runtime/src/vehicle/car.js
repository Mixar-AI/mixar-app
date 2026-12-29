// SPDX-FileCopyrightText: 2026 Patch
// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// A realistic car on Rapier, in real units at real gravity. No three.js in this file.
//
// Ported from src/car.js of Patch's "Realistic car" block (https://git.patch.gg/patch/car.git @ 96d732c, MIT). Rapier only
// carries the rigid body and answers the ray queries; everything a car does is worked out here and applied as forces:
// springs and dampers at each wheel, tyres with a proper slip curve (tyres.js), an engine, a gearbox and differentials.
//
// Where that came from, all MIT, notices in third_party/patch-car/:
// - The tyre (a Pacejka curve, combined slip by normalised slip, load sensitivity) follows Godot-Advanced-Vehicle by Dechode.
// - The gearbox logic, anti-roll bars, damping ratios, brake balance, ABS, traction control and steering assists follow
//   Godot-Easy-Vehicle-Physics by David Shoemaker, Dechode and Baron Wittman.
// - What counts as upside down, and hopping to right itself, are from folio-2025 by Bruno Simon.
// Changed here: the body comes from the physics system, gravity comes from the world, and `stability`, `downforce` and
// `airLevel` are new.

import { GROUPS } from '../physics/colliders.js';
import { SURFACES, unevenAt } from './surfaces.js';
import { RPM, clamp, dot, rotate } from './maths.js';
import { solveTyres } from './tyres.js';

const ROUNDED = 0.08; // m, the radius of the edges of a "box" shell
const MAX_TILT = 0.4; // How upright (up.y) a slow car must be not to count as on its roof or side

/**
 * The car.
 *
 *   const car = new Car(RAPIER, world, rigidBody, {
 *     wheels: [{ x, y, z, radius, front }, ...], // Wheel centres, ground at y = 0, front +Z. Left is +x. Two at each end.
 *     size: { width, height, length },
 *     tune,                                      // tuneFor(preset, overrides, { wheels, size })
 *     shell: 'car',                              // Or 'box': see solids()
 *     surfaceAt: (collider) => 'tarmac',         // What's under a wheel
 *   });
 *   for (const desc of car.solids()) world.createCollider(desc, rigidBody);
 *   // Each physics step, before world.step():
 *   car.input = { throttle, steer, brake, handbrake };  // throttle and brake 0 to 1, steer -1 to 1 (positive is left)
 *   car.update(dt);
 *   world.step();
 *   car.afterStep(dt);
 *
 * Step at 120 Hz. `car.speed`, `.gear`, `.rpm` and each wheel's `.travelled`, `.slip` and `.surface` are there to read.
 */
export class Car {
	constructor(RAPIER, world, body, { wheels, size, tune, shell = 'car', surfaceAt = null }) {
		this.RAPIER = RAPIER;
		this.world = world;
		this.body = body;
		this.tune = tune;
		this.size = size;
		this.shell = shell;
		this.surfaceAt = surfaceAt;
		this.gravity = Math.hypot(world.gravity.x, world.gravity.y, world.gravity.z) || 9.81;
		this.input = { throttle: 0, steer: 0, brake: 0, handbrake: 0 };
		this.listeners = new Map();
		this.steer = 0;
		this.gear = 1;
		this.rpm = tune.idle;
		this.shifting = 0;
		this.sinceShift = 1;
		this.throttleOut = 0;
		this.tractionCut = 0;
		this.wheelsOnGround = 0;
		this.airborne = false;
		this.fallSpeed = 0;
		this.upsideDown = { active: false, wait: 0 };
		this.flipWait = 3; // s on its roof before it rights itself; Infinity never does
		this.righting = 0;
		this.stuckFor = 0;

		const bump = tune.travel * tune.rest;
		this.wheels = wheels.map((w, index) => {
			// The ray starts above the wheel however far up it's pushed, even one as tall as the car.
			const rayStart = Math.max(size.height * 0.5, w.y + bump + 0.1);
			return {
				...w, index, left: w.x > 0, rayStart, ride: rayStart - w.y,
				steerAngle: 0, spin: 0, angle: 0,
				inContact: false, contact: { x: 0, y: 0, z: 0 }, normal: { x: 0, y: 1, z: 0 },
				length: 0, compression: 0, lastCompression: 0, travelled: 0.5, bottomed: false, bottomDepth: 0, dampSpeed: 0, load: 0,
				slipAngle: 0, slipRatio: 0, slip: 0, surface: 'tarmac', rough: 0, fx: 0, fy: 0,
			};
		});
		this.computeSprings();
		this.rayFlags = RAPIER.QueryFilterFlags.EXCLUDE_DYNAMIC | RAPIER.QueryFilterFlags.EXCLUDE_SENSORS;
		this.readBody();
	}

	/**
	 * The solid parts, as collider descs. A "car" is a floorpan with the mass in it, and a cabin. A "box", for a van, a lorry
	 * or a bus, is one box from the floorpan's height to the roof, as long and wide as the car. Friction is low, and wins, so
	 * it slides off what it hits.
	 */
	solids() {
		const R = this.RAPIER;
		const { mass, comHeight, frontWeight } = this.tune;
		const { width, height, length } = this.size;
		// A car's mass is spread along it and held low, so these are a little under a solid box's.
		const inertia = {
			x: ((mass * (height * height + length * length)) / 12) * 0.8,
			y: ((mass * (width * width + length * length)) / 12) * 0.85,
			z: ((mass * (width * width + height * height)) / 12) * 0.75,
		};
		this.inertia = inertia;
		const comZ = this.rearZ + frontWeight * (this.frontZ - this.rearZ);
		const finish = (desc, y, z) => desc.setTranslation(0, y, z).setFriction(0.2).setFrictionCombineRule(R.CoefficientCombineRule.Min).setRestitution(0.1);
		const weigh = (desc, y) => desc.setMassProperties(mass, { x: 0, y: comHeight - y, z: comZ }, inertia, { x: 0, y: 0, z: 0, w: 1 });
		const under = Math.min(0.3 * height, 1.25 * this.driveRadius);
		if (this.shell === 'box') {
			const [hw, hh, hl] = [width / 2, (height - under) / 2, length / 2];
			const edge = Math.min(ROUNDED, hw / 4, hh / 4, hl / 4); // So that it slides along a kerb or a post rather than catching on it
			return [weigh(finish(R.ColliderDesc.roundCuboid(hw - edge, hh - edge, hl - edge, edge), under + hh, 0), under + hh)];
		}
		const shoulder = Math.max(0.68 * height, under + 0.1 * height);
		const y = (shoulder + under) / 2;
		const floor = weigh(finish(R.ColliderDesc.cuboid(0.47 * width, (shoulder - under) / 2, 0.48 * length), y, 0), y);
		const half = ((height - shoulder) * 0.9) / 2;
		const cabin = finish(R.ColliderDesc.cuboid(0.4 * width, half, 0.22 * length), shoulder + half, -0.04 * length).setMass(0);
		return [floor, cabin];
	}

	// Spring and damper rates from the ride frequency and damping ratio you asked for, and what each corner carries.
	computeSprings() {
		const t = this.tune;
		for (const w of this.wheels) {
			const i = w.front ? 0 : 1;
			const share = (w.front ? t.frontWeight : 1 - t.frontWeight) / 2;
			const sprung = t.mass * share;
			w.sprung = sprung;
			const omega = 2 * Math.PI * t.hertz[i];
			w.k = sprung * omega * omega;
			w.c = 2 * t.damping[i] * sprung * omega;
			w.arb = w.k * t.antiRoll[i];
			// The spring holds the corner's weight at the height the model was drawn at: its free length follows.
			w.sag = (sprung * this.gravity) / w.k;
			const droop = t.travel * (1 - t.rest);
			w.maxLength = w.ride + droop;
			w.minLength = Math.max(0.02, w.ride - t.travel * t.rest);
			w.length = w.ride;
			w.opposite = this.wheels.find((o) => o.front === w.front && o.left !== w.left);
			w.inertia = t.wheelInertia;
			w.brakeMax = (t.brakeTorque * (w.front ? t.brakeFront : 1 - t.brakeFront)) / 2;
		}
		this.driven = {
			front: this.wheels.filter((w) => w.front),
			rear: this.wheels.filter((w) => !w.front),
		};
		this.driveWheelCount = (t.frontDrive > 0 ? 2 : 0) + (t.frontDrive < 1 ? 2 : 0);
		this.driveRadius = this.wheels.reduce((sum, w) => sum + w.radius, 0) / this.wheels.length;
		this.frontZ = this.driven.front[0].z;
		this.rearZ = this.driven.rear[0].z;
		this.wheelbase = Math.abs(this.frontZ - this.rearZ);
	}

	on(name, fn) {
		if (!this.listeners.has(name)) this.listeners.set(name, []);
		this.listeners.get(name).push(fn);
		return this;
	}

	emit(name, ...args) {
		for (const fn of this.listeners.get(name) ?? []) fn(...args);
	}

	torqueAt(rpm) {
		const c = this.tune.torqueCurve;
		if (rpm <= c[0][0]) return c[0][1] * this.tune.torque;
		for (let i = 1; i < c.length; i++) {
			if (rpm <= c[i][0]) {
				const a = c[i - 1];
				const b = c[i];
				return (a[1] + ((b[1] - a[1]) * (rpm - a[0])) / (b[0] - a[0])) * this.tune.torque;
			}
		}
		return c[c.length - 1][1] * this.tune.torque;
	}

	ratio() {
		const t = this.tune;
		if (this.gear < 0) return -t.reverse * t.finalDrive;
		return t.gears[this.gear - 1] * t.finalDrive;
	}

	/** Before world.step(). */
	update(dt) {
		this.readBody();
		this.updateSteering(dt);
		this.updateGearbox(dt);
		this.readRoad();
		this.applySuspension(dt);
		solveTyres(this, dt);
		this.applyAir(dt);
		this.applyAssists(dt);
	}

	readBody() {
		const b = this.body;
		const q = b.rotation();
		this.quaternion = { x: q.x, y: q.y, z: q.z, w: q.w };
		this.forward = rotate(q, 0, 0, 1);
		this.up = rotate(q, 0, 1, 0);
		this.side = rotate(q, 1, 0, 0);
		const v = b.linvel();
		this.velocity = { x: v.x, y: v.y, z: v.z };
		this.speed = Math.hypot(v.x, v.y, v.z);
		this.forwardSpeed = dot(v, this.forward);
		this.sideSpeed = dot(v, this.side);
		const w = b.angvel();
		this.angular = { x: w.x, y: w.y, z: w.z };
		this.yawRate = dot(w, this.up);
		const p = b.translation();
		this.position = { x: p.x, y: p.y, z: p.z };
		this.com = b.worldCom();
	}

	// Keyboard steering: a rate limit, a lock that shrinks with speed so full left doesn't just scrub the front tyres, and
	// a little correction towards where the car's going. All but the rate limit are assists.
	updateSteering(dt) {
		const t = this.tune;
		const want = clamp(this.input.steer, -1, 1);
		const rate = want === 0 || Math.sign(want) !== Math.sign(this.steer) ? t.steerRate * 1.7 : t.steerRate;
		this.steer += clamp(want - this.steer, -rate * dt, rate * dt);
		let lock = t.lock;
		const v = Math.abs(this.forwardSpeed);
		let correction = 0;
		if (t.assists && v > 2 && !this.input.handbrake) {
			// The angle that puts the front tyres just past their peak in a steady turn at this speed.
			const surface = SURFACES[this.wheels[0].surface];
			const grip = surface.mu * t.gripScale * this.gravity;
			const steady = Math.atan((this.wheelbase * grip) / (v * v));
			lock = Math.min(t.lock, steady + surface.alpha * 0.95);
			// Sliding: point the wheels where the car's going, more the less you're steering yourself.
			if (this.forwardSpeed > 2 && !this.airborne) {
				const beta = Math.atan2(this.sideSpeed, Math.abs(this.forwardSpeed));
				correction = clamp(beta * 0.65 * (1 - Math.abs(this.steer) * 0.6), -t.lock * 0.7, t.lock * 0.7);
			}
		}
		const angle = clamp(this.steer * lock + correction, -t.lock, t.lock);
		this.roadAngle = angle;
		for (const w of this.wheels) {
			if (!w.front) continue;
			// Ackermann: the inside wheel turns a little more.
			const inside = angle > 0 === w.left;
			w.steerAngle = angle * (inside ? 1.06 : 0.94);
		}
	}

	updateGearbox(dt) {
		const t = this.tune;
		this.sinceShift += dt;
		if (this.shifting > 0) {
			this.shifting -= dt;
			if (this.shifting <= 0 && this.nextGear !== undefined) {
				this.gear = this.nextGear;
				this.nextGear = undefined;
				this.sinceShift = 0;
			}
		}
		// Forward or reverse: only from nearly stopped, and only with a foot asking for it.
		if (this.reverseRequest && Math.abs(this.forwardSpeed) < 1.2 && this.gear > 0) this.gear = -1;
		if (this.forwardRequest && Math.abs(this.forwardSpeed) < 1.2 && this.gear < 0) this.gear = 1;
		if (this.gear < 0 || this.shifting > 0) return;
		// Up at the redline, from what the road speed says so wheelspin doesn't shift it. Down when there's room below.
		const spin = Math.abs(this.forwardSpeed) / this.driveRadius;
		const rpmHere = spin * this.ratio() * RPM;
		if (this.sinceShift > 0.35) {
			if (rpmHere > t.redline * 0.96 && this.gear < t.gears.length) this.shift(this.gear + 1);
			else if (this.gear > 1) {
				const below = spin * t.gears[this.gear - 2] * t.finalDrive * RPM;
				const low = this.input.throttle > 0.5 ? 0.82 : 0.62;
				if (below < t.redline * low) this.shift(this.gear - 1);
			}
		}
	}

	shift(to) {
		if (this.shifting > 0) return;
		this.nextGear = to;
		this.shifting = this.tune.shiftTime;
		this.emit('shift', to);
	}

	readRoad() {
		const R = this.RAPIER;
		let contacts = 0;
		for (const w of this.wheels) {
			const c = rotate(this.quaternion, w.x, w.rayStart, w.z);
			const origin = { x: this.position.x + c.x, y: this.position.y + c.y, z: this.position.z + c.z };
			const dir = { x: -this.up.x, y: -this.up.y, z: -this.up.z };
			const reach = w.maxLength + w.radius;
			const hit = this.up.y > 0.05 ? this.world.castRayAndGetNormal(new R.Ray(origin, dir), reach, true, this.rayFlags, GROUPS.QUERY_SOLID, undefined, this.body) : null;
			if (hit && hit.timeOfImpact > 1e-4) {
				const d = hit.timeOfImpact;
				w.inContact = true;
				w.contact = { x: origin.x + dir.x * d, y: origin.y + dir.y * d, z: origin.z + dir.z * d };
				w.normal = hit.normal;
				const name = this.surfaceAt ? this.surfaceAt(hit.collider) : 'tarmac';
				w.surface = SURFACES[name] ? name : 'tarmac';
				// Eased from one surface's roughness to the next, so the edge between them isn't a bump of its own.
				w.rough += (SURFACES[w.surface].rough - w.rough) * 0.04;
				const free = d - w.radius - w.rough * unevenAt(w.contact.x, w.contact.z);
				w.length = Math.max(w.minLength, free);
				w.bottomed = free < w.minLength;
				w.bottomDepth = w.bottomed ? w.minLength - free : 0;
				contacts++;
			} else {
				w.inContact = false;
				w.length = w.maxLength;
				w.bottomed = false;
				w.bottomDepth = 0;
			}
			w.compression = w.ride + w.sag - w.length; // Metres from the spring's free length
			w.travelled = (w.maxLength - w.length) / this.tune.travel; // 0 at full droop, 1 fully compressed
		}
		if (contacts === 0) this.fallSpeed = Math.max(0, -this.velocity.y);
		if (this.airborne && contacts >= 3) this.emit('land', this.fallSpeed);
		if (contacts === 0) {
			if (!this.airborne) this.emit('takeoff');
			this.airborne = true;
		} else if (contacts >= 3) this.airborne = false;
		this.wheelsOnGround = contacts;
	}

	applySuspension(dt) {
		const t = this.tune;
		for (const w of this.wheels) {
			const speed = (w.compression - w.lastCompression) / dt;
			w.lastCompression = w.compression;
			w.load = 0;
			if (!w.inContact) continue;
			const damp = speed > 0 ? t.bump : t.rebound;
			// A wheel here has no weight and a tyre no give, so a kink in the road would reach the damper all at once. This is that give.
			w.dampSpeed += (speed - w.dampSpeed) * (1 - Math.exp(-dt / t.tyreGive));
			let force = w.k * w.compression + w.c * damp * clamp(w.dampSpeed, -2.5, 2.5);
			force += w.arb * (w.compression - w.opposite.compression);
			// The bump stop: stiff going in, and it gives almost nothing back coming out, or a hard landing is a trampoline.
			if (w.bottomed) force += speed > 0 ? w.k * 5 * w.bottomDepth + w.c * 2.5 * speed : w.k * 0.5 * w.bottomDepth;
			// No corner takes more than this, however hard the landing: past it the body lands on its own bottom.
			force = clamp(force, 0, w.sprung * this.gravity * 7);
			if (dot(w.normal, this.up) < 0.2) continue;
			w.load = force;
			const impulse = force * dt;
			this.body.applyImpulseAtPoint({ x: w.normal.x * impulse, y: w.normal.y * impulse, z: w.normal.z * impulse }, w.contact, true);
		}
	}

	applyAir(dt) {
		const v = this.velocity;
		const u = this.up;
		const drag = 0.5 * 1.225 * this.tune.dragArea * this.speed;
		const press = this.wheelsOnGround >= 2 ? this.tune.downforce * this.forwardSpeed * this.forwardSpeed : 0;
		this.body.applyImpulse({ x: (-v.x * drag - u.x * press) * dt, y: (-v.y * drag - u.y * press) * dt, z: (-v.z * drag - u.z * press) * dt }, true);
	}

	// Mixar's: the two things that keep somebody new to it on the road. On the ground, turn the car at the rate its front
	// wheels ask for, no faster than the tyres could, so it doesn't spin. In the air, bring it level so it lands on its wheels.
	applyAssists(dt) {
		const t = this.tune;
		const { up, forward, side, angular, inertia } = this;
		if (!inertia || this.righting > 0) return;
		let pitch = 0;
		let yaw = 0;
		let roll = 0;
		if (t.stability > 0 && this.wheelsOnGround >= 2 && Math.abs(this.forwardSpeed) > 3) {
			const v = this.forwardSpeed;
			const most = (SURFACES[this.wheels[0].surface].mu * t.gripScale * this.gravity) / Math.abs(v);
			const wanted = clamp((v * Math.tan(this.roadAngle)) / this.wheelbase, -most, most);
			const held = this.input.handbrake > 0 ? 0.2 : 1; // The handbrake is for sliding
			yaw = clamp((wanted - this.yawRate) * 9, -14, 14) * t.stability * held;
		}
		if (t.airLevel > 0 && this.wheelsOnGround === 0 && up.y > -0.2) {
			// How far the car's side and nose are off level, and how fast they're turning.
			pitch = clamp(forward.y * 14 - dot(angular, side) * 5, -10, 10) * t.airLevel;
			roll = clamp(-side.y * 14 - dot(angular, forward) * 5, -10, 10) * t.airLevel;
		}
		if (!pitch && !yaw && !roll) return;
		const p = pitch * inertia.x * dt;
		const y = yaw * inertia.y * dt;
		const r = roll * inertia.z * dt;
		this.body.applyTorqueImpulse({ x: side.x * p + up.x * y + forward.x * r, y: side.y * p + up.y * y + forward.y * r, z: side.z * p + up.z * y + forward.z * r }, true);
	}

	/** After world.step(). */
	afterStep(dt) {
		this.readBody();
		for (const w of this.wheels) w.angle += w.spin * dt;
		// Folio's test for lying on its roof or side. Then it hops and turns itself over, however long you set.
		const u = this.upsideDown;
		const down = this.up.y < MAX_TILT && (this.speed < 6 || u.active); // Its own hop is quicker than that
		if (down !== u.active) {
			u.active = down;
			u.wait = 0;
			this.emit(down ? 'upsideDown' : 'rightSideUp');
		}
		if (this.righting > 0) this.guideRighting(dt);
		else if (u.active) {
			u.wait += dt;
			if (u.wait >= this.flipWait) {
				u.wait = 0;
				this.flip();
			}
		}
		// Stuck: a foot down for a good while and hardly moving.
		if (Math.abs(this.input.throttle) + Math.abs(this.input.brake) > 0.5 && this.speed < 0.6) {
			this.stuckFor += dt;
			if (this.stuckFor > 3) {
				this.stuckFor = 0;
				this.emit('stuck');
			}
		} else this.stuckFor = 0;
	}

	/**
	 * Hops and turns the car over, whichever way it's lying. The turn is guided all the way up and down, so it arrives
	 * level with no spin left to tip it straight back over. It's the one thing here that isn't physics: real cars don't.
	 */
	flip() {
		const v = this.body.linvel();
		this.body.setLinvel({ x: v.x * 0.5, y: 0.66 * this.gravity, z: v.z * 0.5 }, true);
		this.righting = 1.5;
		this.emit('flip');
	}

	guideRighting(dt) {
		this.righting -= dt;
		const u = this.up;
		const angle = Math.acos(clamp(u.y, -1, 1));
		let ax = -u.z;
		let az = u.x;
		const len = Math.hypot(ax, az);
		if (len < 1e-3) {
			ax = this.forward.x;
			az = this.forward.z;
		} else {
			ax /= len;
			az /= len;
		}
		const rate = Math.min(4.5, angle * 5);
		this.body.setAngvel({ x: ax * rate, y: 0, z: az * rate }, true);
		if (this.righting <= 0 || (angle < 0.03 && this.wheelsOnGround > 0)) this.righting = 0;
	}

	/** Forget how it was moving, after the body has been put somewhere: stopped, in first, wheels straight. */
	stop() {
		this.body.setLinvel({ x: 0, y: 0, z: 0 }, true);
		this.body.setAngvel({ x: 0, y: 0, z: 0 }, true);
		this.readBody();
		this.airborne = false;
		this.fallSpeed = 0;
		this.stuckFor = 0;
		this.righting = 0;
		this.upsideDown.active = false;
		this.upsideDown.wait = 0;
		this.gear = 1;
		this.shifting = 0;
		this.nextGear = undefined;
		this.rpm = this.tune.idle;
		this.steer = 0;
		this.tractionCut = 0;
		for (const w of this.wheels) {
			w.spin = 0;
			w.slipAngle = 0;
			w.slipRatio = 0;
			w.slip = 0;
			w.lastCompression = w.compression;
		}
	}
}
