// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { isUnder } from '../core/family.js';

const QUIET = 0.15; // s between two `collision` events of one pair, unless the second is much harder
const CLEAR = 0.005; // m a visitor has to be out of a sensor to have left: resting on its very edge is not coming and going
const WAIT = 4; // steps a new contact gets to push before it's taken for a near miss

/**
 * Turns Rapier's collider events into the entities' `collision`, `trigger_enter` and `trigger_exit`.
 *
 * Rapier reports pairs of colliders and an entity may have several, so pairs are kept: one enter when the first of an
 * entity's colliders goes in, one exit when the last comes out. Rapier also misses some that do overlap (see overlap.js), so
 * its word is only taken for being inside; being outside is checked. A contact is reported a step after it starts, because only
 * then has the solver worked out how hard it was. What a sensor rides on is no visitor of its. Everything is read out of Rapier before any listener runs: a listener may
 * destroy the very bodies involved.
 */
export class Contacts {
	constructor(physics) {
		this.physics = physics;
		this.inside = new Map(); // "sensor|other" -> { sensor, other, pairs }: the pairs Rapier says overlap, none when only we say so
		this.fresh = new Map(); // "a|b" -> { a, b, pairs, steps, impulse }
		this.lately = new Map(); // "a|b" -> { at, impulse }
		this.buffer = [];
	}

	/** After world.step(queue): read the events, then tell the entities. */
	process(queue) {
		const buffer = this.buffer;
		buffer.length = 0;
		queue.drainCollisionEvents((first, second, started) => buffer.push([first, second, started]));
		const news = [];
		for (const [first, second, started] of buffer) this.sort(first, second, started, news);
		this.check(news);
		this.measure(news);
		for (const tell of news) tell();
	}

	sort(first, second, started, news) {
		const a = this.physics.partOf(first);
		const b = this.physics.partOf(second);
		if (!a || !b || a.record === b.record) return;
		if (a.sensor && b.sensor) return;
		if (a.sensor || b.sensor) {
			const sensor = (a.sensor ? a : b).record;
			const other = (a.sensor ? b : a).record;
			if (other.type === 'static') return; // The ground is not a visitor
			this.trigger(sensor, other, `${first}|${second}`, started, news);
			return;
		}
		if (a.probe || b.probe) return;
		const key = pairKey(a.record, b.record);
		if (started) {
			let contact = this.fresh.get(key);
			if (!contact) this.fresh.set(key, (contact = { a: a.record, b: b.record, pairs: [], steps: 0, impulse: 0 }));
			contact.pairs.push(a.record === contact.a ? [first, second] : [second, first]);
		}
	}

	trigger(sensor, other, pair, started, news) {
		const visit = this.inside.get(visitKey(sensor, other));
		if (!started) visit?.pairs.delete(pair); // `check` decides whether that was all
		else if (visit || !isUnder(sensor.entity, other.entity)) (visit || this.enter(sensor, other, news)).pairs.add(pair);
	}

	enter(sensor, other, news) {
		const visit = { sensor, other, pairs: new Set() };
		this.inside.set(visitKey(sensor, other), visit);
		news.push(() => tellTrigger('trigger_enter', sensor, other));
		return visit;
	}

	/** Who has really left, and who is in a sensor without Rapier having noticed. */
	check(news) {
		const { physics } = this;
		for (const [key, { sensor, other, pairs }] of this.inside) {
			if (pairs.size || physics.meets(sensor, other, CLEAR)) continue;
			this.inside.delete(key);
			news.push(() => tellTrigger('trigger_exit', sensor, other));
		}
		const active = [...physics.records.values()].filter((record) => record.entity.active);
		const sensors = active.filter((record) => record.hasSensor);
		if (!sensors.length) return;
		for (const other of active) {
			if (other.type === 'static' || !physics.hasSolid(other)) continue; // A coin that turns moves, but nothing notices it
			for (const sensor of sensors) {
				if (sensor === other || !physics.isNear(sensor, other) || this.inside.has(visitKey(sensor, other))) continue;
				if (sensor.type === 'static' && other.type === 'dynamic' && other.rigid.isSleeping()) continue;
				if (!isUnder(sensor.entity, other.entity) && physics.meets(sensor, other)) this.enter(sensor, other, news);
			}
		}
	}

	/** How hard each new contact pushes, once it does. */
	measure(news) {
		const world = this.physics.world;
		for (const [key, contact] of this.fresh) {
			let impulse = 0;
			let point = null;
			let normal = null;
			let most = 0;
			for (const [first, second] of contact.pairs) {
				const one = world.getCollider(first);
				const two = world.getCollider(second);
				if (!one || !two) continue;
				world.contactPair(one, two, (manifold, flipped) => {
					for (let i = 0; i < manifold.numContacts(); i++) {
						const push = manifold.contactImpulse(i);
						impulse += push;
						if (push <= most) continue;
						most = push;
						// Rapier's normal runs from the pair's first collider to its second. Ours points away from `b`, at `a`.
						normal = toThree(manifold.normal()).multiplyScalar(flipped ? 1 : -1);
						point = i < manifold.numSolverContacts() ? toThree(manifold.solverContactPoint(i)) : point;
					}
				});
			}
			contact.steps += 1;
			if (impulse > 0) {
				this.fresh.delete(key);
				this.report(contact.a, contact.b, { impulse, point, normal }, news);
			} else if (contact.steps >= WAIT) this.fresh.delete(key);
		}
	}

	/** Queue a `collision` for both sides. `normal` points away from `b`, towards `a`. Also used by the character. */
	report(a, b, { impulse, point, normal }, news) {
		const key = pairKey(a, b);
		const now = this.physics.game.time.elapsed;
		const last = this.lately.get(key);
		if (last && now - last.at < QUIET && impulse < last.impulse * 2) return;
		this.lately.set(key, { at: now, impulse });
		if (this.lately.size > 500) for (const [k, v] of this.lately) if (now - v.at > QUIET) this.lately.delete(k);
		news.push(() => {
			if (!a.entity.destroyed) a.entity.emit('collision', { other: b.entity, impulse, point, normal });
			if (!b.entity.destroyed) b.entity.emit('collision', { other: a.entity, impulse, point, normal: normal && normal.clone().negate() });
		});
	}

	/** A body left the simulation: whatever it was inside, or had inside it, is over. */
	forget(record) {
		const over = [];
		for (const [key, visit] of this.inside) {
			if (visit.sensor !== record && visit.other !== record) continue;
			this.inside.delete(key);
			over.push(visit);
		}
		for (const [key, contact] of this.fresh) if (contact.a === record || contact.b === record) this.fresh.delete(key);
		for (const { sensor, other } of over) tellTrigger('trigger_exit', sensor, other);
	}
}

/** The sensor's entity emits, so the game hears one event, owned by the sensor. The visitor's own listeners hear it too. */
function tellTrigger(name, sensor, other) {
	if (!sensor.entity.destroyed) sensor.entity.emit(name, { other: other.entity, trigger: sensor.entity });
	if (!other.entity.destroyed) other.entity.events.emit(name, { entity: other.entity, other: sensor.entity, trigger: sensor.entity });
}

const visitKey = (sensor, other) => `${sensor.id}|${other.id}`;
const pairKey = (a, b) => (a.id < b.id ? `${a.id}|${b.id}` : `${b.id}|${a.id}`);
const toThree = (v) => new THREE.Vector3(v.x, v.y, v.z);
