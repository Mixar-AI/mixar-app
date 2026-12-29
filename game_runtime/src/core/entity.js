// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Emitter } from './events.js';
import { settleActive, shouldBeActive, showOwn } from './family.js';

const round = (value) => Math.round(value * 1000) / 1000 + 0; // No -0

/**
 * One thing in the game: a three.js object plus the components that give it
 * behaviour. Its `id` is the manifest's entity id (the Blender object's name
 * for anything that came from the scene).
 */
export class Entity {
	constructor(game, id, object3d, def = {}) {
		this.game = game;
		this.id = id;
		this.object3d = object3d;
		/** The manifest entry this entity was made from. Read-only. */
		this.def = def;
		this.tags = new Set(def.tags || []);
		this.components = new Map();
		this.events = new Emitter(game.reportError);
		/** Read-only: `setActive` changes it. An entity is active while it is switched on and so is every entity it sits under. */
		this.active = true;
		/** Its own switch: what `setActive` was last told. */
		this._on = true;
		/** The physics system's handle for this entity's rigid body, or null. Set by the `body` component. */
		this.body = null;
		this.destroyed = false;
	}

	/** Where its object is within what it sits under. `game.snapshot()` has the place in the world. */
	get position() {
		return this.object3d.position;
	}
	get quaternion() {
		return this.object3d.quaternion;
	}

	get(type) {
		return this.components.get(type) || null;
	}
	has(type) {
		return this.components.has(type);
	}
	hasTag(tag) {
		return this.tags.has(tag);
	}

	/** Add a component while the game runs. Before the game initialises, list it in the manifest instead. */
	add(type, props = {}) {
		return this.game._addComponent(this, type, props, true);
	}

	remove(type) {
		const component = this.components.get(type);
		if (!component) return;
		this.components.delete(type);
		this.game._dropComponent(component);
	}

	on(name, fn) {
		return this.events.on(name, fn);
	}
	off(name, fn) {
		this.events.off(name, fn);
	}

	/** Tell this entity's listeners, then the game's, with `entity` added to the payload. */
	emit(name, payload = {}) {
		this.events.emit(name, payload);
		this.game.events.emit(name, { ...payload, entity: this });
	}

	/**
	 * Hide or show: an inactive entity is not drawn, not simulated and its components do not update. The entities under it go
	 * with it, and come back with it unless they were switched off themselves.
	 */
	setActive(active) {
		active = !!active;
		if (this.destroyed || (active === this._on && this.active === shouldBeActive(this))) return;
		this._on = active;
		showOwn(this);
		settleActive(this);
	}

	/** Remove from the game for good, with every entity under it. */
	destroy() {
		this.game.destroy(this);
	}

	/** What a playtest reads. The place and rotation are the world's, whatever the entity sits under. */
	snapshot() {
		const p = new THREE.Vector3();
		const q = new THREE.Quaternion();
		if (this.object3d) this.object3d.getWorldPosition(p);
		// Multiplied up, not read out of the world matrix: a mirrored object's matrix splits into a turn it doesn't have.
		for (let object = this.object3d; object; object = object.parent) q.premultiply(object.quaternion);
		const components = {};
		for (const [type, component] of this.components) {
			const snap = component.snapshot();
			if (snap !== null && snap !== undefined) components[type] = snap;
		}
		return {
			id: this.id,
			active: this.active,
			tags: [...this.tags],
			position: [round(p.x), round(p.y), round(p.z)],
			rotation: [round(q.x), round(q.y), round(q.z), round(q.w)],
			components,
		};
	}
}
