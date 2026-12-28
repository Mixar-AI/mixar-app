// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { carrierOf } from '../core/family.js';
import { System } from '../core/system.js';
import { BODY_DEFAULTS } from './body.js';
import { GROUPS, createCollider, describeColliders, quat, thicken, vec } from './colliders.js';
import { Contacts } from './contacts.js';
import { checkPose, frameInverse, toQuaternion, toVector, worldPose, worldRotation, writeWorldPose } from './frames.js';
import { outlineOf, overlaps } from './overlap.js';
import { loadRapier } from './rapier.js';
import { BodyRecord } from './record.js';

const GRAVITY = [0, -9.81, 0];
const SENSOR_MARGIN = 0.1; // m added round a sensor fitted to a mesh, so that touching looks like touching

/** Rigid bodies, sensors, rays and the events they make, on Rapier. `game.physics`. */
export class PhysicsSystem extends System {
	static id = 'physics';
	static order = 100;

	constructor(game) {
		super(game);
		/** The Rapier module and its world. Null until `init`. */
		this.RAPIER = null;
		this.world = null;
		this.warnings = [];
		this.records = new Map(); // Entity -> BodyRecord
		this.parts = new Map(); // collider handle -> { record, sensor, probe, position, rotation }, placed on its body
		this.order = null; // The records, parents before children
		this.stale = false; // Rays would miss bodies added or moved since the last step
		this.staleSensors = false; // The same, for sensors that ride on something: only a ray that asks for sensors minds
	}

	async init() {
		const R = await loadRapier();
		const settings = (this.game.manifest.settings && this.game.manifest.settings.physics) || {};
		this.gravity = toVector(settings.gravity || GRAVITY);
		this.world = new R.World(vec(this.gravity));
		this.world.timestep = this.game.time.fixedDt;
		this.queue = new R.EventQueue(true);
		this.contacts = new Contacts(this);
		this.RAPIER = R;
		this.game.on('active_changed', ({ entity, active }) => this.setActive(entity, active));
		this.game.on('entity_destroyed', ({ entity }) => this.removeBody(entity));
	}

	ready() {
		this.refresh();
	}

	/** Something a playtest should be told that isn't an error. */
	warn(message) {
		if (this.warnings.includes(message) || this.warnings.length >= 20) return;
		this.warnings.push(message);
		if (!this.game.headless) console.warn(`[mixar] ${message}`);
	}

	// --- Bodies
	/** Give an entity a body from `body` props (see the `body` component). Replaces the one it has. Returns Rapier's RigidBody. */
	addBody(entity, props = {}) {
		const R = this.need();
		checkPose(entity);
		this.removeBody(entity);
		const p = { ...BODY_DEFAULTS, ...props };
		const type = p.type === 'dynamic' || p.type === 'kinematic' ? p.type : 'static';
		const desc = type === 'dynamic' ? R.RigidBodyDesc.dynamic() : type === 'kinematic' ? R.RigidBodyDesc.kinematicPositionBased() : R.RigidBodyDesc.fixed();
		desc.setLinearDamping(p.linear_damping).setAngularDamping(p.angular_damping).setGravityScale(p.gravity_scale).setCcdEnabled(!!p.ccd);
		if (p.lock_rotation) desc.lockRotations();
		const rigid = this.world.createRigidBody(desc);
		const record = this.track(new BodyRecord(entity, rigid, { type, surface: p.surface }));
		const pose = record.current;
		rigid.setTranslation(vec(pose.position), false);
		rigid.setRotation(quat(pose.quaternion), false);

		const { descs, warning } = describeColliders(R, entity, { ...p, type }, frameInverse(pose.position, pose.quaternion), p.sensor && !p.size ? SENSOR_MARGIN : 0);
		if (warning) this.warn(warning);
		const colliders = [];
		for (const d of descs) {
			d.setFriction(p.friction).setRestitution(p.restitution).setDensity(p.sensor ? 0 : 1);
			colliders.push(this.addCollider(record, d, { sensor: !!p.sensor }));
		}
		if (type === 'dynamic' && !p.sensor) {
			// Set as a density, so the mass is spread through the shape and the body turns as something that heavy would.
			const volume = rigid.mass();
			const density = p.mass > 0 && volume > 0 ? p.mass / volume : p.density;
			for (const collider of colliders) collider.setDensity(density);
			rigid.recomputeMassPropertiesFromColliders();
			if (!(rigid.mass() > 0)) this.warn(`"${entity.id}": this dynamic body has no volume, so nothing will move it`);
		}
		if (!entity.active) rigid.setEnabled(false);
		return rigid;
	}

	/**
	 * Take in a rigid body that a component made for itself (a car's, a character's), so that everything here works for it
	 * too. `options`: { type, surface, offset, driver } as in BodyRecord. Then `addCollider` for each of its colliders.
	 */
	adopt(entity, rigid, options) {
		this.removeBody(entity);
		const record = this.track(new BodyRecord(entity, rigid, options));
		rigid.setTranslation(vec(record.current.position), true);
		rigid.setRotation(quat(record.current.quaternion), true);
		if (!entity.active) rigid.setEnabled(false);
		return record;
	}

	track(record) {
		this.records.set(record.entity, record);
		this.order = null;
		this.stale = true;
		record.entity.body = record.rigid;
		return record;
	}

	/** Make a collider from a desc on a record's body, and hear its events. `sensor`: reports, blocks nothing. `probe`: only sensors notice it. */
	addCollider(record, desc, { sensor = false, probe = false } = {}) {
		const R = this.RAPIER;
		const T = R.ActiveCollisionTypes;
		desc.setSensor(sensor).setCollisionGroups(sensor ? GROUPS.SENSOR : probe ? GROUPS.PROBE : GROUPS.SOLID);
		if (sensor || record.type !== 'static') desc.setActiveEvents(R.ActiveEvents.COLLISION_EVENTS);
		// A sensor has to notice a character, which is kinematic; by default Rapier only tests pairs with a dynamic body in them.
		if (sensor) desc.setActiveCollisionTypes(T.DEFAULT | T.KINEMATIC_FIXED | T.KINEMATIC_KINEMATIC);
		const collider = createCollider(this.world, sensor ? thicken(R, desc) : desc, record.rigid);
		if (!record.entity.active) collider.setEnabled(false);
		record.handles.push(collider.handle);
		record.outline = null;
		record.hasSensor ||= sensor;
		record.hasBulk ||= !sensor;
		this.order = null;
		this.parts.set(collider.handle, { record, sensor, probe, position: desc.translation, rotation: desc.rotation });
		this.stale = true;
		return collider;
	}

	removeBody(entity) {
		const record = this.records.get(entity);
		if (!record || !this.world) return;
		this.records.delete(entity);
		this.order = null;
		this.stale = true;
		for (const handle of record.handles) this.parts.delete(handle);
		this.world.removeRigidBody(record.rigid);
		if (entity.body === record.rigid) entity.body = null;
		this.contacts.forget(record);
	}

	/**
	 * Make sure an entity notices what enters it. With no body it gets a sensor: the `shape` and `size` asked for, or a box
	 * fitted to its mesh, or 1 m. A solid body gets a sensor just outside it, so touching a solid hazard counts.
	 */
	ensureSensor(entity, { shape = null, size = null, radius = null, height = null } = {}) {
		this.need();
		const own = entity.get('body');
		if (own && !this.records.has(entity) && own.enabled) own.init();
		const record = this.records.get(entity);
		const props = { type: 'static', sensor: true, collider: shape || 'auto', size, radius, height };
		if (!record) return this.addBody(entity, props);
		if (record.hasSensor) return record.rigid;
		const { descs } = describeColliders(this.RAPIER, entity, { ...props, collider: shape || 'box' }, frameInverse(record.current.position, record.current.quaternion), size ? 0 : SENSOR_MARGIN);
		for (const desc of descs) this.addCollider(record, desc.setDensity(0), { sensor: true });
		return record.rigid;
	}

	setActive(entity, active) {
		const record = this.records.get(entity);
		if (!record) return;
		if (active) this.place(record, true);
		record.rigid.setEnabled(active);
		// Rapier passes that on to the colliders in its next step; until then rays would still meet something that's gone.
		for (const handle of record.handles) this.world.getCollider(handle)?.setEnabled(active);
		if (!active) this.contacts.forget(record);
		this.stale = true;
	}

	/**
	 * Put an entity somewhere, still. `position` is where its object's origin goes and `rotation` a quaternion for the
	 * object, both in the world. A car or a character is lifted clear if that would leave it in the ground.
	 */
	teleport(entity, position, rotation = null) {
		const record = this.records.get(entity);
		const object = entity.object3d;
		const at = toVector(position);
		const facing = rotation ? toQuaternion(rotation) : null;
		if (!record) {
			if (object.parent) object.position.copy(object.parent.worldToLocal(at));
			else object.position.copy(at);
			if (facing) object.quaternion.copy(facing);
			return;
		}
		if (record.driver && record.driver.onTeleport) {
			record.driver.onTeleport(at, facing);
			return;
		}
		writeWorldPose(object, at, facing || worldRotation(object, new THREE.Quaternion()));
		this.place(record, true);
	}

	/** Bring a body to where its object is now. */
	place(record, still = false) {
		record.readObject(record.current);
		record.settle();
		record.remember();
		const { rigid, current } = record;
		rigid.setTranslation(vec(current.position), true);
		rigid.setRotation(quat(current.quaternion), true);
		if (still && record.type === 'dynamic') {
			rigid.setLinvel({ x: 0, y: 0, z: 0 }, true);
			rigid.setAngvel({ x: 0, y: 0, z: 0 }, true);
		}
		this.stale = true;
	}

	velocityOf(entity) {
		const record = this.records.get(entity);
		const out = new THREE.Vector3();
		if (!record) return out;
		if (record.type === 'dynamic') {
			const v = record.rigid.linvel();
			return out.set(v.x, v.y, v.z);
		}
		return out.subVectors(record.current.position, record.previous.position).divideScalar(this.game.time.fixedDt);
	}

	setVelocity(entity, velocity) {
		const record = this.records.get(entity);
		const v = toVector(velocity);
		if (!record) return;
		if (record.driver && record.driver.onVelocity) record.driver.onVelocity(v);
		else if (record.type === 'dynamic') record.rigid.setLinvel(vec(v), true);
	}

	/** A push in N·s through the centre of mass, or at a world `point`. */
	applyImpulse(entity, impulse, point = null) {
		const record = this.records.get(entity);
		const v = toVector(impulse);
		if (!record || record.type !== 'dynamic') return;
		if (point) record.rigid.applyImpulseAtPoint(vec(v), vec(toVector(point)), true);
		else record.rigid.applyImpulse(vec(v), true);
	}

	// --- Questions
	/** Make rays see what was added or moved since the last step. The queries here call it; call it before using `world` directly. */
	refresh({ sensors = false } = {}) {
		if (!this.world || !(this.stale || (sensors && this.staleSensors))) return;
		this.world.propagateModifiedBodyPositionsToColliders();
		this.world.updateSceneQueries();
		this.stale = this.staleSensors = false;
	}

	/**
	 * The first thing a ray meets, or null. `exclude` is an entity or a list of them; sensors are ignored unless `sensors`.
	 * `normal` faces back towards the ray.
	 */
	raycast(origin, direction, maxDistance = 1000, { exclude = null, sensors = false } = {}) {
		const R = this.need();
		this.refresh({ sensors });
		const from = toVector(origin);
		const along = toVector(direction);
		if (along.lengthSq() < 1e-12) return null;
		along.normalize();
		const skip = exclude ? new Set(Array.isArray(exclude) ? exclude : [exclude]) : null;
		const allowed = skip ? (collider) => !skip.has(this.entityOfCollider(collider)) : undefined;
		const hit = this.world.castRayAndGetNormal(new R.Ray(vec(from), vec(along)), maxDistance, true, undefined, sensors ? GROUPS.QUERY_ALL : GROUPS.QUERY_SOLID, undefined, undefined, allowed);
		if (!hit) return null;
		return {
			entity: this.entityOfCollider(hit.collider),
			point: from.addScaledVector(along, hit.timeOfImpact),
			normal: new THREE.Vector3(hit.normal.x, hit.normal.y, hit.normal.z),
			distance: hit.timeOfImpact,
		};
	}

	/** `{ record, sensor, probe }` for a collider or its handle. */
	partOf(collider) {
		return this.parts.get(typeof collider === 'object' && collider ? collider.handle : collider);
	}

	entityOfCollider(collider) {
		const part = this.partOf(collider);
		return part ? part.record.entity : null;
	}

	/** What a collider is made of, for tyres and footsteps: its body's `surface`. */
	surfaceOf(collider) {
		const part = this.partOf(collider);
		return (part && part.record.surface) || 'tarmac';
	}

	/** What the sensors' own check needs of a record's colliders. Worked out once, when something first comes near. */
	outline(record) {
		return (record.outline ||= outlineOf(this.RAPIER, this.world, this.parts, record));
	}

	/** Is there anything of it for a sensor to notice? */
	hasSolid(record) {
		return this.outline(record).solids.length > 0;
	}

	/** Could anything of one touch anything of the other, wherever they're turned? */
	isNear(a, b) {
		const reach = this.outline(a).reach + this.outline(b).reach;
		return a.current.position.distanceToSquared(b.current.position) <= reach * reach;
	}

	/** Is a solid part of `other` in a sensor of `sensor`, or within `slack` metres of it? Exact, where Rapier's own test isn't. */
	meets(sensor, other, slack = 0) {
		const { sensors } = this.outline(sensor);
		const { solids } = this.outline(other);
		return sensors.some((one) => solids.some((two) => overlaps(one, sensor.current, two, other.current, slack)));
	}

	// --- The step
	need() {
		if (!this.world) throw new Error('Physics is not available: Rapier did not load');
		return this.RAPIER;
	}

	/** The records, parents before children, so a child's local pose is worked out from where its parent now is. */
	list() {
		if (this.order) return this.order;
		this.order = [...this.records.values()].sort((a, b) => a.depth - b.depth);
		for (const record of this.order) record.rides = !record.leads && !record.hasBulk && this.isLed(record.entity);
		return this.order;
	}

	/** Is there an entity above this one that's written from its body? */
	isLed(entity) {
		for (let above = carrierOf(entity); above; above = carrierOf(above)) if (this.records.get(above)?.leads) return true;
		return false;
	}

	fixedUpdate() {
		// The frame left objects part-way between two steps. Put the true poses back, unless somebody moved them since.
		for (const record of this.list()) {
			if (record.type === 'static' || !record.entity.active) continue;
			if (record.wasMoved()) {
				if (record.leads) this.followObject(record);
				else record.frameDriven = true;
			} else if (!record.frameDriven) record.write(record.current);
		}
		this.refresh();
	}

	/** Somebody set the position of an object its body leads: go there, keeping the speed. */
	followObject(record) {
		if (!record.driver || !record.driver.onTeleport) {
			this.place(record);
			return;
		}
		const position = new THREE.Vector3();
		const quaternion = new THREE.Quaternion();
		worldPose(record.entity.object3d, position, quaternion);
		record.driver.onTeleport(position, quaternion, true);
	}

	stepWorld(dt) {
		for (const record of this.list()) {
			if (!record.entity.active) continue;
			if (record.leads) {
				if (record.wasMoved()) this.followObject(record);
				record.settle();
				continue;
			}
			const moved = record.wasMoved();
			if (record.type === 'static') {
				if (moved || (record.carried && this.carriedAway(record))) this.unfix(record);
				else continue;
			}
			record.settle();
			if (!moved && !record.carried) continue;
			record.readObject(record.current);
			record.remember();
			record.rigid.setNextKinematicTranslation(vec(record.current.position));
			record.rigid.setNextKinematicRotation(quat(record.current.quaternion));
		}
		this.world.timestep = dt;
		this.world.step(this.queue);
		this.stale = this.staleSensors = false;
		for (const record of this.list()) {
			if (!record.entity.active) continue;
			if (record.leads) {
				record.readRigid(record.current);
				record.write(record.current);
			} else if (record.rides && this.carriedAway(record)) this.bringAlong(record);
		}
		this.contacts.process(this.queue);
	}

	/** What it rides on has only now got to where this step takes it. Put the sensor there too, or it would always be a step behind. */
	bringAlong(record) {
		if (record.type === 'static') this.unfix(record);
		record.readObject(record.current);
		record.rigid.setTranslation(vec(record.current.position), true);
		record.rigid.setRotation(quat(record.current.quaternion), true);
		this.staleSensors = true;
	}

	/** Has the object under this body been carried off by its parent? */
	carriedAway(record) {
		record.readObject(carried);
		return carried.position.distanceToSquared(record.current.position) > 1e-10 || Math.abs(carried.quaternion.dot(record.current.quaternion)) < 1 - 1e-9;
	}

	/** Something moves this "static" body after all (a mover, an animation, a script): it's kinematic from here on. */
	unfix(record) {
		record.type = 'kinematic';
		record.rigid.setBodyType(this.RAPIER.RigidBodyType.KinematicPositionBased, true);
	}

	update(_dt, alpha) {
		for (const record of this.list()) {
			if (record.type === 'static' || record.frameDriven || !record.entity.active) continue;
			if (record.wasMoved()) continue; // Moved since the last step: the next step takes it from there
			record.draw(alpha);
		}
	}

	snapshot() {
		const count = { static: 0, kinematic: 0, dynamic: 0 };
		for (const record of this.records.values()) count[record.type] += 1;
		return { bodies: count, colliders: this.parts.size, warnings: [...this.warnings] };
	}

	dispose() {
		if (!this.world) return;
		for (const record of this.records.values()) record.entity.body = null;
		this.records.clear();
		this.parts.clear();
		this.order = null;
		this.queue.free();
		this.world.free();
		this.world = null;
	}
}
const carried = { position: new THREE.Vector3(), quaternion: new THREE.Quaternion() };
