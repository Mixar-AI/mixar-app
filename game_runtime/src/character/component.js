// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Component } from '../core/component.js';
import { GROUPS } from '../physics/colliders.js';
import { checkPose, frameInverse, worldPose } from '../physics/frames.js';
import { boundsOf, ownMeshes } from '../physics/geometry.js';
import { Animator } from './animator.js';
import { Footing } from './footing.js';

const UP = new THREE.Vector3(0, 1, 0);
const SKIN = 0.02; // m kept between the capsule and everything else
const THINNER = 0.01; // m of that the controller knows of, so that the floor it walks on isn't in its way
const MASS = 70; // kg, for what it pushes and what it stands on
const GRIP = 14; // 1/s: how quickly it takes up a new speed on the ground
const COYOTE = 0.1; // s after walking off an edge in which it can still jump
const EARLY = 0.12; // s before landing in which a press still counts
const FALLING = 0.15; // s off the ground before it looks like falling, so stairs don't
const FASTEST_FALL = 55; // m/s
const APART = 0.3; // s without touching something before running into it again is news
const WEDGED = 0.1; // s its fall has to be held up by things too steep to stand on before it counts as standing
const wrap = (angle) => Math.atan2(Math.sin(angle), Math.cos(angle));
const round = (value) => Math.round(value * 100) / 100;

const spot = new THREE.Vector3();
const turn = new THREE.Quaternion();
const facing = new THREE.Vector3();

/** Somebody on foot. See the engine guide's "character" topic. */
export class Character extends Component {
	static type = 'character';
	static defaults = {
		controls: 'player',
		height: 1.8,
		radius: 0.35,
		speed: 4,
		run_speed: 7,
		jump_height: 1.2,
		air_control: 0.3,
		turn_speed: 10,
		step_height: 0.35,
		slope_limit: 50,
		animations: {},
	};
	/** After scripts and movers, so it goes along with a platform that moved this step. */
	static order = 50;

	constructor(entity, props) {
		super(entity, props);
		/** m/s, its own: a platform's isn't in it. */
		this.velocity = new THREE.Vector3();
		this.feet = new THREE.Vector3();
		this.grounded = false;
		this.given = null;
		this.sinceGround = Infinity;
		this.wantsJump = 0;
		this.standingOn = null;
		this.held = 0;
		this.touching = new Map(); // BodyRecord -> when, in game time
		this.lifted = false;
	}

	init() {
		const { entity, game, props } = this;
		const physics = game.physics;
		if (!physics || !physics.world) throw new Error('The `character` component needs the physics system');
		if (entity.destroyed) return;
		checkPose(entity);
		const R = physics.RAPIER;
		const height = Math.max(0.1, props.height);
		const radius = Math.min(props.radius, height / 2 - SKIN);
		this.height = height;

		const { offset, tall } = this.stand();
		if (tall && (tall > height * 1.4 || tall < height * 0.6)) physics.warn(`"${entity.id}": the model is ${round(tall)} m tall and its character ${height} m: set "height" and "radius" to suit`);
		const rigid = physics.world.createRigidBody(R.RigidBodyDesc.kinematicPositionBased());
		this.record = physics.adopt(entity, rigid, { type: 'kinematic', offset, driver: this });
		// The skin is under its feet too, so the capsule is that much shorter and the feet still touch the ground.
		const half = Math.max(0.01, (height - SKIN) / 2 - radius);
		this.collider = physics.addCollider(this.record, R.ColliderDesc.capsule(half, radius).setTranslation(0, (height + SKIN) / 2, 0).setFriction(0));
		// To a sensor its feet are in the ground by as much: one that ends level with the floor, like a pool, is walked into.
		physics.addCollider(this.record, R.ColliderDesc.capsule(half + SKIN, radius).setTranslation(0, (height - SKIN) / 2, 0).setDensity(0), { probe: true });

		const slope = THREE.MathUtils.degToRad(Math.min(89, Math.max(1, props.slope_limit)));
		const walker = physics.world.createCharacterController(THINNER);
		walker.setMaxSlopeClimbAngle(slope);
		walker.setMinSlopeSlideAngle(slope);
		walker.setApplyImpulsesToDynamicBodies(true);
		walker.setCharacterMass(MASS);
		this.walker = walker;
		// Its steps and its hold on the ground, which the controller gets wrong on big ground.
		this.footing = new Footing(physics, rigid, { half, radius, skin: SKIN, slack: SKIN - THINNER, step: Math.max(0, props.step_height), flattest: Math.cos(slope) });

		this.animator = new Animator(entity.object3d, game.platform.animations || [], props.animations, tall || height, (message) => physics.warn(`"${entity.id}": ${message}`));
	}

	/** Where the model is about its feet: `offset` is the object's pose in an upright frame at its feet, `tall` its height. */
	stand() {
		const position = new THREE.Vector3();
		const quaternion = new THREE.Quaternion();
		worldPose(this.entity.object3d, position, quaternion);
		// A rig is often lying down in its own axes and stood up by its node. Which of its axes is up says how it was stood up;
		// what's left is the way it's heading.
		const up = UP.clone().applyQuaternion(quaternion.clone().invert());
		const axis = ['x', 'y', 'z'].reduce((a, b) => (Math.abs(up[b]) > Math.abs(up[a]) ? b : a));
		const snapped = new THREE.Vector3();
		snapped[axis] = Math.sign(up[axis]);
		this.upright = new THREE.Quaternion().setFromUnitVectors(snapped, UP);
		const standing = new THREE.Quaternion().setFromAxisAngle(UP, this.headingOf(quaternion));
		const box = boundsOf(ownMeshes(this.entity), frameInverse(position, standing));
		return { offset: { position: new THREE.Vector3(0, box ? -box.min.y : 0, 0), quaternion: this.upright.clone() }, tall: box ? box.max.y - box.min.y : 0 };
	}

	/** The way an object turned like this faces: radians about up, 0 is +z, left positive. */
	headingOf(quaternion) {
		turn.copy(this.upright).invert().premultiply(quaternion);
		// Given an upright facing for a rig that lies down (a spawn marker's), take it as it is.
		if (facing.copy(UP).applyQuaternion(turn).y < 0.7) turn.copy(quaternion);
		facing.set(0, 0, 1).applyQuaternion(turn);
		return Math.atan2(facing.x, facing.z);
	}

	// --- Walking it
	/**
	 * Walk it from a script: `{ move_x, move_y, jump, run }`. Here `move_x` and `move_y` run along the world's x and z, from
	 * -1 to 1, whatever the camera does. It holds until the next call, and wins over the player until `setInput(null)`.
	 * Nobody walks while a race is being counted down: what's set then starts at "go".
	 */
	setInput(input) {
		this.given = input ? { move_x: 0, move_y: 0, jump: false, run: false, ...this.given, ...input } : null;
	}

	/** `{ x, z, run, jump }`: where to, in the world, at most 1 long. */
	readInput() {
		const { input, rules } = this.game;
		const out = { x: 0, z: 0, run: false, jump: false };
		if (rules && typeof rules.countdown === 'number') return out;
		if (this.given) {
			Object.assign(out, { x: Number(this.given.move_x) || 0, z: Number(this.given.move_y) || 0, run: !!this.given.run, jump: !!this.given.jump });
		} else if (this.props.controls === 'player' && input) {
			const right = input.axis('move_x') || 0;
			const ahead = input.axis('move_y') || 0;
			const yaw = this.viewYaw();
			if (yaw === null) Object.assign(out, { x: right, z: ahead });
			else Object.assign(out, { x: ahead * Math.sin(yaw) - right * Math.cos(yaw), z: ahead * Math.cos(yaw) + right * Math.sin(yaw) });
			out.run = !!input.down('run');
			out.jump = !!input.pressed('jump');
		}
		const length = Math.hypot(out.x, out.z);
		if (length > 1) {
			out.x /= length;
			out.z /= length;
		}
		return out;
	}

	/** The way "forward" is on the screen, or null with no camera. */
	viewYaw() {
		return this.game.camera ? this.game.camera.yaw : null;
	}

	fixedUpdate(dt) {
		if (!this.walker) return;
		const { props, velocity, record } = this;
		const { physics } = this.game;
		if (!this.lifted) this.liftOut();
		const gravity = -physics.gravity.y;
		const want = this.readInput();

		// Along the ground
		const pace = want.run ? props.run_speed : props.speed;
		const pressing = Math.hypot(want.x, want.z) > 0.01;
		const grip = this.grounded ? GRIP : pressing ? GRIP * props.air_control : 0;
		const ease = 1 - Math.exp(-grip * dt);
		velocity.x += (want.x * pace - velocity.x) * ease;
		velocity.z += (want.z * pace - velocity.z) * ease;

		// Up and down
		this.sinceGround = this.grounded ? 0 : this.sinceGround + dt;
		this.wantsJump = want.jump ? EARLY : this.wantsJump - dt;
		if (this.wantsJump > 0 && this.sinceGround < COYOTE && velocity.y <= 0.01 && props.jump_height > 0 && gravity > 0) {
			velocity.y = Math.sqrt(2 * gravity * props.jump_height);
			this.wantsJump = 0;
			this.sinceGround = Infinity;
			this.grounded = false;
		}
		const move = { x: velocity.x * dt, y: velocity.y * dt - (gravity * dt * dt) / 2, z: velocity.z * dt };
		velocity.y = Math.max(-FASTEST_FALL, velocity.y - gravity * dt);
		const rising = move.y > 0;

		// With what it's standing on. Across, that can be into a wall; up and down it goes along after the rest is worked out.
		const heading = this.headingFrom(record.current.quaternion);
		const carried = this.carry(dt);
		if (carried) {
			move.x += carried.x;
			move.z += carried.z;
		}

		const grounded = this.grounded && !rising;
		if (grounded && this.standingOn) move.y = 0; // The ground is the footing's to find
		const { walker, footing } = this;
		physics.refresh();
		walker.computeColliderMovement(this.collider, move, undefined, GROUPS.QUERY_SOLID);
		const moved = walker.computedMovement();
		this.held = move.y < 0 && walker.computedGrounded() && moved.y > move.y * 0.1 ? this.held + dt : 0;
		const from = record.current.position;
		// The world is as it was before this step, so that's where to look for the ground: not yet carried along.
		const feet = this.feet.set(from.x + moved.x - (carried ? carried.x : 0), from.y + moved.y, from.z + moved.z - (carried ? carried.z : 0));
		// Sent along level ground and turned downwards, it has its head against something too low to get under.
		if (move.y === 0 && moved.y < -0.1 * Math.hypot(move.x, move.z)) feet.copy(from);
		const step = grounded && pressing ? this.stepUp(feet, want) : null;
		this.standingOn = step || footing.settle(feet, from.y, { grounded, rising });
		const landed = !!this.standingOn || this.held > WEDGED;
		this.meet();

		if (landed) velocity.y = 0;
		else if (rising && moved.y < move.y * 0.5) velocity.y = Math.min(velocity.y, 0); // Its head met something
		// Stopped by a wall, it has no speed into it left over to slide off with.
		for (const axis of step ? [] : ['x', 'z']) {
			const own = (feet[axis] - from[axis]) / dt;
			if (Math.abs(own) < Math.abs(velocity[axis]) * 0.5 || own * velocity[axis] < 0) velocity[axis] = own * velocity[axis] > 0 ? own : 0;
		}
		this.grounded = landed;

		if (carried) feet.add(spot.set(carried.x, carried.y, carried.z));
		let to = heading + (carried ? carried.turn : 0);
		if (pressing) to += wrap(Math.atan2(want.x, want.z) - to) * (1 - Math.exp(-props.turn_speed * dt));
		record.rigid.setNextKinematicTranslation({ x: feet.x, y: feet.y, z: feet.z });
		turn.setFromAxisAngle(UP, to);
		record.rigid.setNextKinematicRotation({ x: turn.x, y: turn.y, z: turn.z, w: turn.w });
	}

	/** Onto a step the controller stopped it at. Returns the record it's then on, or null. */
	stepUp(feet, want) {
		for (let i = 0; i < this.walker.numComputedCollisions(); i++) {
			const { normal1 } = this.walker.computedCollision(i);
			const flat = Math.hypot(normal1.x, normal1.z);
			if (normal1.y >= this.footing.flattest || flat < 0.5 || normal1.x * want.x + normal1.z * want.z > -0.05 * flat) continue;
			const onto = this.footing.climb(feet, { x: normal1.x / flat, z: normal1.z / flat });
			if (onto) return onto;
		}
		return null;
	}

	/** The heading of its body, which is always upright. */
	headingFrom(quaternion) {
		facing.set(0, 0, 1).applyQuaternion(quaternion);
		return Math.atan2(facing.x, facing.z);
	}

	/** How far what it stands on is about to take it this step, `{ x, y, z, turn }`, or null. */
	carry(dt) {
		const ground = this.standingOn;
		if (!ground || !this.grounded || !this.game.physics.records.has(ground.entity) || ground.type === 'static') return null;
		const from = this.record.current.position;
		if (ground.type === 'dynamic') {
			const v = ground.rigid.velocityAtPoint({ x: from.x, y: from.y, z: from.z });
			return { x: v.x * dt, y: 0, z: v.z * dt, turn: ground.rigid.angvel().y * dt };
		}
		if (ground.leads) return null; // Another character's head
		// Its object has moved already; its body follows in this step.
		const next = { position: new THREE.Vector3(), quaternion: new THREE.Quaternion() };
		ground.readObject(next);
		const turned = next.quaternion.clone().multiply(ground.current.quaternion.clone().invert());
		spot.copy(from).sub(ground.current.position).applyQuaternion(turned).add(next.position).sub(from);
		if (spot.length() > 1) return null; // It was put somewhere else
		facing.set(0, 0, 1).applyQuaternion(turned);
		return { x: spot.x, y: spot.y, z: spot.z, turn: Math.atan2(facing.x, facing.z) };
	}

	/** `collision` events for what it walks into. The solver hears nothing of that: the skin keeps the two apart. Not for walls and floors. */
	meet() {
		const { physics, time } = this.game;
		const { touching } = this;
		const news = [];
		for (const [record, at] of touching) if (time.elapsed - at > APART) touching.delete(record);
		for (let i = 0; i < this.walker.numComputedCollisions(); i++) {
			const hit = this.walker.computedCollision(i);
			const part = hit && hit.collider && physics.partOf(hit.collider);
			if (!part) continue;
			const other = part.record;
			if (other.type === 'static') continue;
			const known = touching.has(other);
			touching.set(other, time.elapsed);
			if (known) continue;
			const normal = new THREE.Vector3(hit.normal1.x, hit.normal1.y, hit.normal1.z);
			// Its speed over the last step: the controller has already pushed it for this one.
			spot.subVectors(other.current.position, other.previous.position).divideScalar(-time.fixedDt).add(this.velocity);
			const mass = other.type === 'dynamic' ? (MASS * other.rigid.mass()) / (MASS + other.rigid.mass()) : MASS;
			physics.contacts.report(this.record, other, { impulse: mass * Math.max(0, -normal.dot(spot)), point: new THREE.Vector3(hit.witness1.x, hit.witness1.y, hit.witness1.z), normal }, news);
		}
		// Standing on something, it touches it on some steps and hovers on others.
		if (this.standingOn && this.standingOn.type !== 'static') touching.set(this.standingOn, time.elapsed);
		for (const tell of news) tell();
	}

	update(dt) {
		if (!this.animator) return;
		const { props } = this;
		const speed = Math.hypot(this.velocity.x, this.velocity.z);
		let state = 'idle';
		if (!this.grounded && (this.velocity.y > 0.5 || this.sinceGround > FALLING)) state = this.velocity.y > 0 ? 'jump' : 'fall';
		else if (speed > (props.speed + props.run_speed) / 2 && props.run_speed > props.speed) state = 'run';
		else if (speed > 0.25) state = 'walk';
		const made = state === 'run' ? props.run_speed : props.speed;
		this.animator.update(dt, state, state === 'walk' || state === 'run' ? Math.min(1.6, Math.max(0.5, speed / Math.max(made, 0.1))) : 1);
	}

	// --- Putting it somewhere
	/** `physics.teleport` comes through here with a pose for the object; so does a script that moved the object itself (`nudged`), which keeps its speed. */
	onTeleport(position, quaternion, nudged = false) {
		if (!this.record) return;
		const { record } = this;
		const heading = quaternion ? this.headingOf(quaternion) : this.headingFrom(record.current.quaternion);
		const feet = position.clone().sub(record.offset.position);
		if (!nudged) {
			feet.y += this.sunk(feet);
			this.velocity.set(0, 0, 0);
			this.grounded = false;
			this.sinceGround = Infinity;
			this.wantsJump = 0;
		}
		this.standingOn = null;
		record.current.position.copy(feet);
		record.current.quaternion.setFromAxisAngle(UP, heading);
		record.settle();
		record.rigid.setTranslation(record.current.position, true);
		record.rigid.setRotation(record.current.quaternion, true);
		record.write(record.current);
		this.game.physics.stale = true;
	}

	/** `physics.setVelocity`: a jump pad, a knock back. */
	onVelocity(velocity) {
		this.velocity.copy(velocity);
		if (velocity.y > 0) this.grounded = false;
	}

	/** How far its feet would be in the ground here, up to its own height. */
	sunk(feet) {
		const hit = this.game.physics.raycast([feet.x, feet.y + this.height, feet.z], [0, -1, 0], this.height, { exclude: this.entity });
		return hit && hit.distance > 1e-3 ? this.height - hit.distance : 0;
	}

	/** Models are often put down by an origin in their middle, which leaves their feet underground. */
	liftOut() {
		this.lifted = true;
		const { position } = this.record.current;
		const depth = this.sunk(position);
		if (depth < 0.02) return;
		position.y += depth;
		this.record.settle();
		this.record.rigid.setTranslation(position, true);
		this.record.write(this.record.current);
		this.game.physics.stale = true;
	}

	// --- Reading it
	/** m/s over the ground. */
	get speed() {
		return Math.hypot(this.velocity.x, this.velocity.z);
	}
	/** The way it faces: radians about up, 0 is +z, left positive. */
	get heading() {
		return this.record ? this.headingFrom(this.record.current.quaternion) : 0;
	}

	snapshot() {
		if (!this.record) return null;
		return { grounded: this.grounded, speed: round(this.speed), velocity: this.velocity.toArray().map(round) };
	}

	dispose() {
		if (this.animator) this.animator.dispose();
		const { physics } = this.game;
		if (physics && physics.world) {
			if (this.walker) physics.world.removeCharacterController(this.walker);
			if (this.record && physics.records.get(this.entity) === this.record) physics.removeBody(this.entity);
		}
		this.walker = this.footing = this.record = this.animator = null;
	}
}
