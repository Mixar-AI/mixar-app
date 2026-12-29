// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * The base of everything that lives on an entity (`vehicle`, `body`,
 * `collectible`, a user script...). A subclass overrides only the hooks it
 * needs: the kernel calls a hook only on components that override it.
 *
 * Order of one fixed step (120 Hz by default, only while the game is playing):
 *   systems.fixedUpdate -> components.fixedUpdate -> physics.stepWorld
 *   -> components.postPhysics -> systems.postPhysics
 * Order of one rendered frame:
 *   (0..n fixed steps) -> systems.update -> components.update
 *   -> components.lateUpdate -> systems.lateUpdate (camera, then render last)
 */
export class Component {
	/** The manifest key, e.g. "vehicle". Required on every subclass. */
	static type = '';
	/** Props a manifest may leave out. Shallow-merged under the manifest's props. */
	static defaults = {};
	/** Component types this one needs on the same entity; added with their defaults if missing. */
	static requires = [];
	/** Lower runs first, among components, in every hook. */
	static order = 0;

	constructor(entity, props) {
		this.entity = entity;
		this.game = entity.game;
		this.props = props;
		this.enabled = true;
	}

	/** Once, after every entity exists and every system is initialised. May be async. */
	init() {}
	/** Once, the first time the game starts playing. */
	start() {}
	/** Each fixed step, before the physics world steps: read input, apply forces. */
	fixedUpdate(_dt) {}
	/** Each fixed step, after the physics world stepped: read results. */
	postPhysics(_dt) {}
	/** Each rendered frame. `alpha` is how far the frame is between the last two fixed steps. */
	update(_dt, _alpha) {}
	/** Each rendered frame, after every update. */
	lateUpdate(_dt) {}
	/** What a playtest should know about this component: small, JSON-safe, or null. */
	snapshot() {
		return null;
	}
	/** Free what init made. */
	dispose() {}
}

/**
 * A user script. A script module default-exports a subclass:
 *
 *   import { Behaviour } from 'mixar';
 *   export default class Spin extends Behaviour {
 *     update(dt) { this.object3d.rotation.y += this.props.speed * dt; }
 *   }
 *
 * The `script` component (core/script.js) loads the module, makes the
 * instance and forwards the entity's events to the `on*` methods below.
 */
export class Behaviour extends Component {
	static type = 'behaviour';

	get object3d() {
		return this.entity.object3d;
	}
	get input() {
		return this.game.input;
	}
	get physics() {
		return this.game.physics;
	}

	/** `event`: { other: Entity|null, point, normal, impulse }. */
	onCollision(_event) {}
	/** This entity's trigger was entered, or this entity entered another's: { trigger, other }. */
	onTriggerEnter(_event) {}
	onTriggerExit(_event) {}
}
