// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { Component } from './component.js';
import { Emitter } from './events.js';
import { Entity } from './entity.js';
import { copyFamily, entitiesUnder, placeCopy, settleActive, shouldBeActive, showOwn } from './family.js';
import { defaultResolveNode } from './nodes.js';
import { defaultRegistry } from './registry.js';
import { SpawnGuard } from './spawn_guard.js';
import { System } from './system.js';
import { Vars } from './vars.js';

const HOOKS = ['fixedUpdate', 'postPhysics', 'update', 'lateUpdate'];
const MAX_ERRORS = 50;
const inOrder = (components) => [...components].sort((a, b) => a.constructor.order - b.constructor.order);

/**
 * The game: the manifest, its systems, its entities and the loop that steps
 * them. It needs no browser: with `headless: true` it runs under Node, which
 * is how the engine's own tests and a playtest's fast-forward work.
 *
 * States: loading -> ready -> playing <-> paused, playing -> won | lost.
 * Fixed steps only happen while playing.
 */
export class Game {
	/**
	 * @param {object} manifest A normalised `mixar.game/1` manifest (core/manifest.js).
	 * @param {object} [options]
	 * @param {Registry} [options.registry] Defaults to a clone of the default registry.
	 * @param {object} [options.scene] The three.js root every entity's object lives under.
	 * @param {boolean} [options.headless] No DOM, no canvas, no audio.
	 * @param {(def, game) => object|null} [options.resolveNode] The three.js object for a manifest entity.
	 * @param {(object3d) => object3d} [options.cloneObject] Deep copy for `spawn` (skinned meshes need SkeletonUtils).
	 * @param {object} [options.platform] What the shell provides: { canvas, container, baseUrl, importScript, storage }.
	 */
	constructor(manifest, options = {}) {
		this.manifest = manifest;
		this.registry = options.registry || defaultRegistry.clone();
		this.headless = !!options.headless;
		this.scene = options.scene || null;
		this.platform = options.platform || {};
		this._resolveNode = options.resolveNode || defaultResolveNode;
		this._cloneObject = options.cloneObject || ((object3d) => object3d.clone(true));

		this.errors = [];
		this.reportError = this.reportError.bind(this);
		this.events = new Emitter(this.reportError);
		this.vars = new Vars(this);
		this.entities = new Map();
		this.systems = new Map();
		this.state = 'loading';

		const hz = (manifest.settings && manifest.settings.physics && manifest.settings.physics.hz) || 120;
		this.time = { hz, fixedDt: 1 / hz, elapsed: 0, steps: 0, frame: 0, dt: 0, alpha: 0, scale: 1 };
		this.maxStepsPerFrame = 8;

		this._accumulator = 0;
		this._systemList = [];
		this._components = [];
		this._hooks = null;
		this._initialised = false;
		this._started = false;
		this._spawned = 0;
		this._making = new SpawnGuard(this);
		this._byObject = new WeakMap();
		this._reporting = false;
	}

	// --- The built-in systems, or null when one is not installed (headless, or left out).
	get input() {
		return this.systems.get('input') || null;
	}
	get physics() {
		return this.systems.get('physics') || null;
	}
	get rules() {
		return this.systems.get('rules') || null;
	}
	get audio() {
		return this.systems.get('audio') || null;
	}
	get camera() {
		return this.systems.get('camera') || null;
	}
	get ui() {
		return this.systems.get('ui') || null;
	}
	get render() {
		return this.systems.get('render') || null;
	}

	/** The entity the player controls: the manifest's `player`, else the first tagged "player". */
	get player() {
		const named = this.manifest.player && this.entities.get(this.manifest.player);
		return named || this.findByTag('player')[0] || null;
	}

	// --- Events
	on(name, fn) {
		return this.events.on(name, fn);
	}
	once(name, fn) {
		return this.events.once(name, fn);
	}
	off(name, fn) {
		this.events.off(name, fn);
	}
	emit(name, payload = {}) {
		this.events.emit(name, payload);
	}

	/** Record an error instead of throwing: a broken script must not stop the game, and a playtest reads this list. */
	reportError(error, where = '') {
		const message = error && error.message ? error.message : String(error);
		const stack = error && error.stack ? String(error.stack).split('\n').slice(0, 4).join('\n') : '';
		const entry = { message, where, stack, at: Math.round(this.time.elapsed * 1000) / 1000 };
		if (this.errors.length < MAX_ERRORS) this.errors.push(entry);
		if (!this.headless && typeof console !== 'undefined') console.error(`[mixar] ${where}: ${message}`, error);
		if (this._reporting) return entry;
		this._reporting = true;
		try {
			this.events.emit('error', entry);
		} finally {
			this._reporting = false;
		}
		return entry;
	}

	// --- Start-up
	/** Make the systems, the entities and their components, and call their `init`. Ends in the `ready` state. */
	async init() {
		const classes = [...this.registry.systems.values()]
			.filter((cls) => !(this.headless && cls.headless === false))
			.sort((a, b) => a.order - b.order);
		for (const cls of classes) {
			const system = new cls(this);
			this.systems.set(cls.id, system);
			this._systemList.push(system);
		}
		for (const system of this._systemList) await this._guardAsync(system, 'init', `system:${system.constructor.id}`);
		for (const def of this.manifest.entities || []) this._makeEntity(def);
		// A script's `init` may make entities. They are set up in another round.
		const done = new Set();
		for (let round = this._sorted(); round.length; round = this._sorted().filter((component) => !done.has(component))) {
			for (const component of round) {
				done.add(component);
				if (!this._isGone(component)) await this._making.during(component.entity, () => this._guardAsync(component, 'init', this._where(component)));
			}
		}
		for (const system of this._systemList) await this._guardAsync(system, 'ready', `system:${system.constructor.id}`);
		this._initialised = true;
		this.setState('ready');
		return this;
	}

	/** Begin (or resume from `ready`) play. The first call runs every `start` hook. A game that's won or lost is over: `restart` it. */
	start() {
		if (!this._initialised) throw new Error('Game.start: call init() first');
		if (this.state === 'won' || this.state === 'lost') return;
		if (!this._started) {
			this._started = true;
			for (const system of this._systemList) this._guard(system, 'start', undefined, undefined, `system:${system.constructor.id}`);
			for (const component of this._sorted()) if (!this._isGone(component)) this._startOne(component);
			this.events.emit('start', {});
		}
		this.setState('playing');
	}

	setState(state, info = {}) {
		if (state === this.state) return;
		const from = this.state;
		this.state = state;
		this.events.emit('state', { ...info, state, from });
	}
	pause() {
		if (this.state === 'playing') this.setState('paused');
	}
	resume() {
		if (this.state === 'paused') this.setState('playing');
	}
	/** End the game as a win. `info`: { message, reason }. */
	win(info = {}) {
		if (this.state === 'playing') this.setState('won', info);
	}
	lose(info = {}) {
		if (this.state === 'playing') this.setState('lost', info);
	}
	/** Ask the shell to start the game over (it reloads the game from its manifest). */
	restart() {
		this.events.emit('restart', {});
	}

	// --- Entities
	find(id) {
		return this.entities.get(id) || null;
	}
	findByTag(tag) {
		return [...this.entities.values()].filter((entity) => entity.tags.has(tag));
	}

	/** The entity a three.js object belongs to: its own, or its nearest ancestor's. Null if none. */
	entityOf(object3d) {
		for (let object = object3d; object; object = object.parent) {
			const entity = this._byObject.get(object);
			if (entity) return entity;
		}
		return null;
	}

	/** Make an entity while the game runs, from a manifest-shaped entry. */
	createEntity(def) {
		const entity = this._making.hasRoom(1, `"${def?.id}"`) ? this._makeEntity(def) : null;
		if (entity) this._goLive([entity]);
		return entity;
	}

	/**
	 * A copy of an existing entity and of every entity under it, with their components.
	 * `options`: { id, position: [x,y,z], rotation: [x,y,z,w] }. The copy of a `Blade` under it is `<id>/Blade`.
	 * The source is usually an inactive "prefab" entity.
	 */
	spawn(sourceId, options = {}) {
		const source = this.entities.get(sourceId);
		if (!source) {
			this.reportError(new Error(`spawn: no entity "${sourceId}"`), 'spawn');
			return null;
		}
		const id = options.id || `${sourceId}#${++this._spawned}`;
		const line = this._making.admit(source, id);
		if (!line) return null;
		const object3d = this._cloneObject(source.object3d);
		const family = copyFamily(source, id, object3d);
		placeCopy(source, object3d, options);
		const copies = family.map(([def, object]) => this._makeEntity(def, object));
		this._goLive(copies, line);
		return copies[0];
	}

	/** Remove an entity for good, with every entity under it. Listeners are told once all of them are gone. */
	destroy(entity) {
		if (!entity || entity.destroyed) return;
		const family = [entity, ...entitiesUnder(entity)].reverse();
		for (const one of family) {
			one.destroyed = true;
			one.active = false;
		}
		for (const one of family) {
			for (const component of [...one.components.values()].reverse()) this._dropComponent(component);
			one.components.clear();
			this.entities.delete(one.id);
			one.object3d?.removeFromParent();
		}
		for (const one of family) this.events.emit('entity_destroyed', { entity: one });
	}

	/** Run a manifest action list: `[{ "do": "add_score", "value": 10 }, ...]`. `context`: { entity, other }. */
	runActions(list, context = {}) {
		for (const item of list || []) {
			const fn = item && this.registry.actions.get(item.do);
			if (!fn) {
				this.reportError(new Error(`Unknown action "${item && item.do}"`), 'action');
				continue;
			}
			try {
				fn(this, item, context);
			} catch (error) {
				this.reportError(error, `action:${item.do}`);
			}
		}
	}

	// --- The loop
	/** One fixed step, if the game is playing. Returns whether it stepped. */
	fixedStep() {
		if (this.state !== 'playing') return false;
		const dt = this.time.fixedDt;
		this._runSystems('fixedUpdate', dt, undefined, true);
		this._runComponents('fixedUpdate', dt);
		const physics = this.systems.get('physics');
		if (physics && physics.enabled && physics.stepWorld) this._guard(physics, 'stepWorld', dt, undefined, 'system:physics');
		this._runComponents('postPhysics', dt);
		this._runSystems('postPhysics', dt, undefined, true);
		this.time.elapsed += dt;
		this.time.steps += 1;
		return true;
	}

	/** `count` fixed steps at once, with no frame in between: a playtest's fast-forward. Returns how many ran. */
	step(count = 1) {
		let done = 0;
		for (let i = 0; i < count; i++) if (this.fixedStep()) done += 1;
		return done;
	}

	/** One rendered frame: `seconds` of real time since the last one. */
	frame(seconds) {
		const time = this.time;
		const dt = Math.min(Math.max(seconds || 0, 0), 0.25) * time.scale;
		time.dt = dt;
		time.frame += 1;
		if (this.state === 'playing') {
			this._accumulator += dt;
			let steps = 0;
			while (this._accumulator >= time.fixedDt && steps < this.maxStepsPerFrame) {
				if (!this.fixedStep()) break;
				this._accumulator -= time.fixedDt;
				steps += 1;
			}
			if (this._accumulator > time.fixedDt) this._accumulator = 0;
			time.alpha = this.state === 'playing' ? this._accumulator / time.fixedDt : 1;
		}
		const playing = this.state === 'playing';
		this._runSystems('update', dt, time.alpha, playing);
		if (playing) {
			this._runComponents('update', dt, time.alpha);
			this._runComponents('lateUpdate', dt);
		}
		this._runSystems('lateUpdate', dt, undefined, playing);
	}

	/** Everything a playtest reads. `ids`: only these entities (default: every entity with a component). */
	snapshot(ids = null) {
		const entities = [];
		for (const entity of this.entities.values()) {
			if (ids ? !ids.includes(entity.id) : entity.components.size === 0) continue;
			entities.push(entity.snapshot());
		}
		const systems = {};
		for (const system of this._systemList) {
			const snap = system.snapshot();
			if (snap !== null && snap !== undefined) systems[system.constructor.id] = snap;
		}
		const round = (value) => Math.round(value * 1000) / 1000;
		return {
			state: this.state,
			time: { elapsed: round(this.time.elapsed), steps: this.time.steps, frame: this.time.frame },
			vars: this.vars.all(),
			entities,
			systems,
			errors: this.errors.slice(-10),
		};
	}

	/** Free everything. Quietly: a game being put away must not score, win or play a sound because its player left a trigger. */
	dispose() {
		this.events.clear();
		for (const entity of this.entities.values()) entity.events.clear();
		for (const entity of [...this.entities.values()]) this.destroy(entity);
		for (const system of [...this._systemList].reverse()) this._guard(system, 'dispose', undefined, undefined, `system:${system.constructor.id}`);
		this._systemList = [];
		this.systems.clear();
		this.events.clear();
	}

	// --- Internals (the Entity calls _addComponent and _dropComponent)
	_makeEntity(def, object3d = null) {
		if (!def || !def.id) {
			this.reportError(new Error('An entity needs an `id`'), 'manifest');
			return null;
		}
		if (this.entities.has(def.id)) {
			this.reportError(new Error(`Two entities are called "${def.id}"`), 'manifest');
			return null;
		}
		let object = object3d;
		if (!object) {
			try {
				object = this._resolveNode(def, this);
			} catch (error) {
				this.reportError(error, `entity:${def.id}`);
				return null;
			}
		}
		if (!object) {
			this.reportError(new Error(`Entity "${def.id}": nothing in the scene is called "${def.node}"`), 'manifest');
			return null;
		}
		const entity = new Entity(this, def.id, object, def);
		this.entities.set(def.id, entity);
		this._byObject.set(object, entity);
		entity._on = def.active !== false;
		if (object3d || !entity._on) showOwn(entity); // What it's a copy of may be hidden
		// Nothing has been set up on this entity yet, so there is nothing to tell. Those under it may be running.
		entity.active = shouldBeActive(entity);
		if (!entity.active) settleActive(entity, { quietly: !this._initialised });
		for (const [type, props] of Object.entries(def.components || {})) this._addComponent(entity, type, props, false);
		return entity;
	}

	/** Set up entities made while the game runs, in the order `init` has, and tell of each once all of them are there. */
	_goLive(entities, line) {
		this._making.join(entities, line);
		if (!this._initialised) return; // `init` sets them up
		for (const component of inOrder(entities.flatMap((entity) => [...entity.components.values()]))) this._initLive(component);
		for (const entity of entities) if (!entity.destroyed) this._making.during(entity, () => this.events.emit('entity_created', { entity }));
	}

	_addComponent(entity, type, props, live) {
		const cls = this.registry.components.get(type);
		if (!cls) {
			this.reportError(new Error(`Entity "${entity.id}": unknown component "${type}"`), 'manifest');
			return null;
		}
		if (entity.components.has(type)) return entity.components.get(type);
		for (const need of cls.requires || []) if (!entity.components.has(need)) this._addComponent(entity, need, {}, live);
		const component = new cls(entity, { ...cls.defaults, ...(props || {}) });
		entity.components.set(type, component);
		this._components.push(component);
		this._hooks = null;
		if (live && this._initialised) this._initLive(component);
		return component;
	}

	_initLive(component) {
		const where = this._where(component);
		Promise.resolve()
			.then(() => this._isGone(component) || this._making.during(component.entity, () => component.init()))
			.then(() => this._started && !this._isGone(component) && this._startOne(component))
			.catch((error) => {
				component.enabled = false;
				this.reportError(error, `${where}.init`);
			});
	}

	_startOne(component) {
		this._making.during(component.entity, () => this._guard(component, 'start', undefined, undefined, this._where(component)));
	}

	/** Dropped before its turn to be set up or started came: another one's hook, or a script, destroyed its entity. */
	_isGone(component) {
		return component.entity.components.get(component.constructor.type) !== component;
	}

	_dropComponent(component) {
		const at = this._components.indexOf(component);
		if (at >= 0) this._components.splice(at, 1);
		this._hooks = null;
		component.enabled = false;
		this._guard(component, 'dispose', undefined, undefined, this._where(component));
	}

	_where(component) {
		return `${component.entity.id}.${component.constructor.type}`;
	}

	_sorted() {
		return inOrder(this._components);
	}

	/** For each hook, only the systems and components that override it. Rebuilt when the set changes. */
	_hookLists() {
		if (this._hooks) return this._hooks;
		const hooks = { component: {}, system: {} };
		const components = this._sorted();
		for (const hook of HOOKS) {
			hooks.component[hook] = components.filter((c) => c[hook] !== Component.prototype[hook]);
			hooks.system[hook] = this._systemList.filter((s) => s[hook] !== System.prototype[hook]);
		}
		this._hooks = hooks;
		return hooks;
	}

	_runComponents(hook, a, b) {
		for (const component of this._hookLists().component[hook]) {
			const entity = component.entity;
			if (!component.enabled || !entity.active || entity.destroyed) continue;
			this._guard(component, hook, a, b, this._where(component));
		}
	}

	_runSystems(hook, a, b, playing) {
		for (const system of this._hookLists().system[hook]) {
			if (!system.enabled || !(playing || system.constructor.runsWhenPaused)) continue;
			this._guard(system, hook, a, b, `system:${system.constructor.id}`);
		}
	}

	/** Call a hook; on a throw, log it and switch the offender off so one bug is one error, not one per frame. */
	_guard(target, hook, a, b, where) {
		try {
			return target[hook](a, b);
		} catch (error) {
			if (hook !== 'dispose') target.enabled = false;
			this.reportError(error, `${where}.${hook}`);
			return undefined;
		}
	}

	async _guardAsync(target, hook, where) {
		try {
			await target[hook]();
		} catch (error) {
			target.enabled = false;
			this.reportError(error, `${where}.${hook}`);
		}
	}
}
