// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { Component } from '../core/component.js';

export const BODY_DEFAULTS = {
	type: 'static',
	collider: 'auto',
	size: null,
	radius: null,
	height: null,
	mass: null,
	density: 500,
	friction: 0.7,
	restitution: 0.1,
	linear_damping: 0,
	angular_damping: 0.05,
	gravity_scale: 1,
	lock_rotation: false,
	ccd: false,
	sensor: false,
	surface: 'tarmac',
};

/** Components that make a moving body of their own. */
const OWNERS = ['vehicle', 'character'];

/** A rigid body: something solid, something that falls, or a sensor. All the work is in the physics system. */
export class Body extends Component {
	static type = 'body';
	static defaults = BODY_DEFAULTS;
	/** Before anything that asks for a sensor or drives over it. */
	static order = -100;

	init() {
		const { entity, game } = this;
		const physics = game.physics;
		if (!physics || !physics.world) throw new Error('The `body` component needs the physics system');
		if (entity.destroyed || physics.records.has(entity)) return;
		const owner = OWNERS.find((type) => entity.has(type));
		if (owner) {
			physics.warn(`"${entity.id}" has a "${owner}", which makes its own body: its "body" is ignored`);
			return;
		}
		if (!this.props.sensor && this.props.type !== 'dynamic') {
			// A car's door as a solid of its own would fight the car it's on.
			const carrier = movingParent(entity);
			if (carrier) {
				physics.warn(`"${entity.id}" is part of "${carrier.id}", which moves and has its own body: its "body" is ignored`);
				return;
			}
		}
		physics.addBody(entity, this.props);
		this.mine = true;
	}

	/** Rapier's RigidBody, for anything this engine doesn't wrap. */
	get rigid() {
		return this.entity.body;
	}

	snapshot() {
		const record = this.mine && this.game.physics && this.game.physics.records.get(this.entity);
		if (!record) return null;
		if (record.type === 'static') return { type: record.type };
		const v = this.game.physics.velocityOf(this.entity);
		const round = (x) => Math.round(x * 1000) / 1000;
		return { type: record.type, velocity: [round(v.x), round(v.y), round(v.z)], sleeping: record.rigid.isSleeping() };
	}

	dispose() {
		if (this.mine && this.game.physics) this.game.physics.removeBody(this.entity);
	}
}

/** The nearest entity above this one that physics moves about, or null. */
function movingParent(entity) {
	for (let object = entity.object3d.parent; object; object = object.parent) {
		const above = entity.game.entityOf(object);
		if (!above) return null;
		const body = above.get('body');
		if (OWNERS.some((type) => above.has(type)) || (body && body.props.type === 'dynamic' && !body.props.sensor)) return above;
		object = above.object3d;
	}
	return null;
}
