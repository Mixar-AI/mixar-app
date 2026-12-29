// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Component } from '../core/component.js';
import { checkPose } from '../physics/frames.js';
import { Car } from './car.js';
import { fitCar } from './fit.js';
import { WheelRig } from './rig.js';
import { PRESETS, SHELLS, readTune, shellOf, tuneFor } from './tune.js';

const UP = new THREE.Vector3(0, 1, 0);
const SAFE_EVERY = 0.25; // s between looking for a safe spot,
const SAFE_AGE = 1.5; // and how long ago the one gone back to was, so it isn't the edge of the cliff
const SAFE_KEPT = 16;
const SETTLING = 0.6; // s after being put down in which a landing isn't news
const round = (value, digits = 100) => Math.round(value * digits) / digits;
const share = (value) => Math.min(1, Math.max(0, Number(value) || 0));
const still = () => ({ throttle: 0, brake: 0, steer: 0, handbrake: 0 });
/** What a player held on the start line reads too: the handbrake keeps a car on a slope where it is. */
const waiting = () => ({ ...still(), handbrake: 1 });

/** A car that drives. Give it any model; see the engine guide's "vehicle" topic. */
export class Vehicle extends Component {
	static type = 'vehicle';
	static defaults = {
		controls: 'player',
		wheels: null,
		wheel_data: null,
		size: null,
		shell: null,
		forward: '+z',
		preset: 'sport',
		tune: {},
		auto_flip: true,
	};
	/** After scripts and movers, so a car answers what they did this step. */
	static order = 50;

	constructor(entity, props) {
		super(entity, props);
		/** The physics: see car.js. Null until init. */
		this.car = null;
		this.given = null;
		this.safe = [];
		this.sinceSafe = 0;
		this.sincePlaced = 0;
		this.onSolid = 0;
		this.lifted = false;
	}

	init() {
		const { entity, game, props } = this;
		const physics = game.physics;
		if (!physics || !physics.world) throw new Error('The `vehicle` component needs the physics system');
		if (entity.destroyed) return;
		checkPose(entity);
		if (!PRESETS[props.preset]) physics.warn(`"${entity.id}": there is no vehicle preset "${props.preset}", so it is a "sport" (${Object.keys(PRESETS).join(', ')})`);
		const known = props.shell === null || SHELLS.includes(props.shell);
		const shell = known && props.shell ? props.shell : shellOf(props.preset);
		if (!known) physics.warn(`"${entity.id}": there is no vehicle shell ${JSON.stringify(props.shell)}, so it is a "${shell}" (${SHELLS.join(', ')})`);
		const { wheels, size, parts, offset, forward, warnings } = fitCar(entity, props);
		for (const warning of warnings) physics.warn(warning);
		props.forward = forward; // The camera goes by it, so it has to be what the car really does

		const R = physics.RAPIER;
		const rigid = physics.world.createRigidBody(R.RigidBodyDesc.dynamic().setCanSleep(false).setCcdEnabled(true).setAngularDamping(0.05));
		this.record = physics.adopt(entity, rigid, { type: 'dynamic', offset, driver: this });
		const asked = readTune(props.tune);
		for (const problem of asked.problems) physics.warn(`"${entity.id}": ${problem}`);
		const tune = tuneFor(props.preset, asked.tune, { wheels, size });
		this.car = new Car(R, physics.world, rigid, { wheels, size, tune, shell, surfaceAt: (collider) => this.standOn(collider) });
		this.car.flipWait = props.auto_flip ? 2 : Infinity;
		for (const desc of this.car.solids()) physics.addCollider(this.record, desc);
		// What sensors notice: the whole car down to the road, so it picks up what passes between its wheels.
		const probe = R.ColliderDesc.cuboid(size.width / 2, size.height / 2, size.length / 2).setTranslation(0, size.height / 2, 0).setDensity(0);
		physics.addCollider(this.record, probe, { probe: true });
		this.offset = offset;
		this.rig = new WheelRig(entity, this.car, parts, offset);
		this.home = this.pose();

		this.car.on('land', (speed) => {
			if (speed > 1 && this.sincePlaced > SETTLING) entity.emit('vehicle_land', { speed: round(speed) });
		});
		this.car.on('upsideDown', () => entity.emit('vehicle_flip', {}));
		// A foot down for three seconds and going nowhere, tipped against something: worth a hop. On its wheels, it's just a wall.
		this.car.on('stuck', () => {
			if (props.auto_flip && (this.car.up.y < 0.8 || this.car.wheelsOnGround < 2)) this.car.flip();
		});
	}

	standOn(collider) {
		const part = this.game.physics.partOf(collider);
		if (part && part.record.type === 'static') this.onSolid += 1;
		return part ? part.record.surface : 'tarmac';
	}

	// --- Driving it
	/**
	 * Drive from a script: `{ throttle, brake, steer, handbrake }`, throttle and brake 0 to 1, steer -1 to 1 with left
	 * positive. It holds until the next call, and wins over the player until `setInput(null)`. Nobody drives while a race is
	 * being counted down: what's set then starts at "go".
	 */
	setInput(input) {
		this.given = input ? { ...still(), ...this.given, ...input } : null;
	}

	readInput() {
		const { input, rules } = this.game;
		if (rules && typeof rules.countdown === 'number') return waiting();
		if (this.given) {
			const g = this.given;
			return { throttle: share(g.throttle), brake: share(g.brake), steer: Math.min(1, Math.max(-1, Number(g.steer) || 0)), handbrake: share(g.handbrake) };
		}
		if (this.props.controls !== 'player' || !input) return still();
		return { throttle: share(input.axis('throttle')), brake: share(input.axis('brake')), steer: input.axis('steer') || 0, handbrake: input.down('handbrake') ? 1 : 0 };
	}

	fixedUpdate(dt) {
		if (!this.car) return;
		if (!this.lifted) this.liftOut();
		const { input } = this.game;
		if (this.props.controls === 'player' && !this.given && input && input.pressed('reset')) this.reset();
		this.car.input = this.readInput();
		this.onSolid = 0;
		this.car.update(dt);
	}

	postPhysics(dt) {
		if (!this.car) return;
		this.car.afterStep(dt);
		this.sincePlaced += dt;
		this.sinceSafe += dt;
		if (this.sinceSafe < SAFE_EVERY) return;
		this.sinceSafe = 0;
		const { car } = this;
		// All four wheels on something that stays put, more or less level and pointing where it's going.
		if (this.onSolid < 4 || car.up.y < 0.85 || Math.abs(car.sideSpeed) > 4 || car.righting > 0) return;
		this.safe.push({ at: this.game.time.elapsed, ...this.pose() });
		if (this.safe.length > SAFE_KEPT) this.safe.shift();
	}

	update(dt, alpha) {
		if (this.rig) this.rig.update(dt, alpha, this.game.time.fixedDt);
	}

	// --- Putting it somewhere
	/** Where the car itself is: on the ground under its middle, and the way it's heading (rad about up, 0 is +z, left positive). */
	pose() {
		const { position, forward } = this.car;
		return { position: new THREE.Vector3(position.x, position.y, position.z), yaw: Math.atan2(forward.x, forward.z) };
	}

	/**
	 * Back on its wheels, stopped. With no `position`, at the last place it stood safely; with one, there (the object's
	 * origin, lifted clear of the ground). `yaw` is the way its nose points: radians about up, 0 is +z, positive left.
	 */
	reset(position = null, yaw = null) {
		if (!this.car) return;
		if (position) {
			const heading = new THREE.Quaternion().setFromAxisAngle(UP, yaw ?? this.pose().yaw);
			this.putDown(this.standing(toPoint(position), heading), heading);
		} else {
			const now = this.game.time.elapsed;
			const spot = [...this.safe].reverse().find((s) => now - s.at >= SAFE_AGE) || this.safe[0] || this.home;
			const heading = new THREE.Quaternion().setFromAxisAngle(UP, yaw ?? spot.yaw);
			this.putDown(spot.position.clone(), heading);
			this.safe = [{ ...spot, at: now - SAFE_AGE }];
		}
	}

	/** `physics.teleport` comes through here with a pose for the object; so does a script that moved the object itself (`nudged`), which keeps its speed. */
	onTeleport(position, quaternion, nudged = false) {
		if (!this.car) return;
		if (nudged) {
			this.game.physics.place(this.record);
			return;
		}
		const heading = quaternion ? quaternion.clone().multiply(this.offset.quaternion.clone().invert()) : new THREE.Quaternion().setFromAxisAngle(UP, this.pose().yaw);
		this.putDown(this.standing(position, heading), heading);
	}

	/** The car's own place when its object's origin is at `position`. */
	standing(position, heading) {
		return position.clone().sub(this.offset.position.clone().applyQuaternion(heading));
	}

	/** How far a car standing at `position` is sunk into the ground, at worst: up to its own height. */
	sunk(position, heading) {
		const above = this.car.size.height;
		let deepest = 0;
		for (const w of [{ x: 0, z: 0 }, ...this.car.wheels]) {
			const from = new THREE.Vector3(w.x, 0, w.z).applyQuaternion(heading).add(position);
			from.y += above;
			const hit = this.game.physics.raycast(from, [0, -1, 0], above, { exclude: this.entity });
			if (hit && hit.distance > 1e-3) deepest = Math.max(deepest, above - hit.distance);
		}
		return deepest;
	}

	/** Put the car's own origin (its middle, on the ground) at `position`, or above it if the ground there is higher. */
	putDown(position, heading) {
		const { record } = this;
		record.current.position.copy(position);
		record.current.position.y += this.sunk(position, heading) + 0.01;
		record.current.quaternion.copy(heading);
		record.settle();
		record.rigid.setTranslation(record.current.position, true);
		record.rigid.setRotation(record.current.quaternion, true);
		record.write(record.current);
		this.game.physics.stale = true;
		this.car.stop();
		this.safe = [];
		this.sincePlaced = 0;
		this.entity.emit('teleported', {});
	}

	/** Models are often put down by an origin in their middle, which leaves the wheels underground. */
	liftOut() {
		this.lifted = true;
		const { position, quaternion } = this.record.current;
		if (this.car.up.y < 0.9 || this.sunk(position, quaternion) < 0.05) return;
		this.putDown(position.clone(), quaternion.clone());
		this.home = this.pose();
	}

	// --- Reading it
	/** m/s over the ground, however it's pointing. */
	get speed() {
		return this.car ? Math.hypot(this.car.velocity.x, this.car.velocity.z) : 0;
	}
	/** m/s along its nose: negative going backwards. */
	get forwardSpeed() {
		return this.car ? this.car.forwardSpeed : 0;
	}
	get rpm() {
		return this.car ? this.car.rpm : 0;
	}
	/** Where `rpm` ends: `{ idle, redline }`. */
	get revs() {
		return this.car ? { idle: this.car.tune.idle, redline: this.car.tune.redline } : { idle: 0, redline: 1 };
	}
	/** 1 and up going forward, -1 in reverse. */
	get gear() {
		return this.car ? this.car.gear : 1;
	}
	/** How hard the engine is being worked, 0 to 1. */
	get throttle() {
		return this.car ? this.car.throttleOut : 0;
	}
	/** The wheels' turn as a share of full lock, left positive. */
	get steer() {
		return this.car ? this.car.steer : 0;
	}
	get grounded() {
		return this.car ? this.car.wheelsOnGround >= 2 : false;
	}
	/** The worst tyre's slip: past 1 it's sliding. For skid marks, smoke and squeal. */
	get slip() {
		return this.car ? Math.max(...this.car.wheels.map((w) => (w.inContact ? w.slip : 0))) : 0;
	}

	snapshot() {
		if (!this.car) return null;
		return {
			speed: round(this.speed),
			speed_kmh: round(this.speed * 3.6, 10),
			rpm: Math.round(this.rpm),
			gear: this.gear,
			grounded: this.grounded,
			upside_down: this.car.upsideDown.active,
			throttle: round(this.throttle),
			steer: round(this.steer),
		};
	}

	dispose() {
		if (this.rig) this.rig.dispose();
		if (this.record && this.game.physics && this.game.physics.records.get(this.entity) === this.record) this.game.physics.removeBody(this.entity);
		this.car = this.rig = null;
	}
}

const toPoint = (value) => (Array.isArray(value) ? new THREE.Vector3().fromArray(value) : new THREE.Vector3(value.x, value.y, value.z));
