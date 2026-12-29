// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { Component } from './component.js';
import { defaultRegistry } from './registry.js';

/**
 * Runs a game's own scripts on an entity.
 *
 *   "script": { "files": [{ "src": "script_door.js", "props": { "speed": 2 } }] }
 *
 * Each file default-exports a `Behaviour` subclass. The component makes one
 * instance per file and forwards every hook to it. The instances are guarded
 * one by one: a script that fails to load, or throws, is one logged error and
 * is switched off, while the entity's other scripts and components carry on.
 */
export class ScriptComponent extends Component {
	static type = 'script';
	static defaults = { files: [] };

	constructor(entity, props) {
		super(entity, props);
		/** `{ src, behaviour }`, in file order. */
		this.instances = [];
		this._running = false;
		this._disposed = false;
		this._stops = [];
	}

	/** The running behaviour of one file, for another script to talk to. */
	get(src) {
		const found = this.instances.find((item) => item.src === src);
		return found ? found.behaviour : null;
	}

	async init() {
		for (const file of this.props.files || []) {
			const src = file && file.src;
			const made = await this._load(src, (file && file.props) || {});
			if (this._disposed) return;
			if (made) this.instances.push({ src, behaviour: made });
		}
		const { game } = this;
		this._stops = [
			game.on('collision', (event) => this._contact('onCollision', event)),
			game.on('trigger_enter', (event) => this._trigger('onTriggerEnter', event)),
			game.on('trigger_exit', (event) => this._trigger('onTriggerExit', event)),
		];
	}

	async _load(src, props) {
		const where = this._where(src);
		try {
			const Class = behaviourClass(await importScript(this.game, src));
			if (this._disposed) return null;
			const behaviour = new Class(this.entity, { ...Class.defaults, ...props });
			await this.game._making.during(this.entity, () => behaviour.init());
			if (this._disposed) behaviour.dispose();
			return this._disposed ? null : behaviour;
		} catch (error) {
			this.game.reportError(error, `${where}.init`);
			return null;
		}
	}

	start() {
		if (this._disposed) return;
		this._running = true;
		this._call('start');
	}
	fixedUpdate(dt) {
		this._call('fixedUpdate', dt);
	}
	postPhysics(dt) {
		this._call('postPhysics', dt);
	}
	update(dt, alpha) {
		this._call('update', dt, alpha);
	}
	lateUpdate(dt) {
		this._call('lateUpdate', dt);
	}

	snapshot() {
		const out = {};
		for (const { src, behaviour } of this.instances) {
			try {
				const snap = behaviour.snapshot();
				if (snap !== null && snap !== undefined) out[src] = snap;
			} catch (error) {
				this.game.reportError(error, `${this._where(src)}.snapshot`);
			}
		}
		return Object.keys(out).length ? out : null;
	}

	dispose() {
		this._disposed = true;
		this._running = false;
		for (const stop of this._stops) stop();
		for (const { src, behaviour } of this.instances) {
			try {
				behaviour.dispose();
			} catch (error) {
				this.game.reportError(error, `${this._where(src)}.dispose`);
			}
		}
		this.instances = [];
	}

	// --- Internals
	_where(src) {
		return `${this.entity.id}.script(${src})`;
	}

	/** One hook on every instance; hooks wait for `start`, so an entity spawned mid-game never updates half made. */
	_call(hook, a, b) {
		if (!this._running) return;
		for (const { src, behaviour } of this.instances) {
			if (!behaviour.enabled) continue;
			try {
				behaviour[hook](a, b);
			} catch (error) {
				behaviour.enabled = false;
				this.game.reportError(error, `${this._where(src)}.${hook}`);
			}
		}
	}

	/** `collision { entity, other, ... }`: the script sees the other side as `other`, whichever side it is on. */
	_contact(hook, event) {
		if (event.entity !== this.entity || !this.entity.active) return;
		this._call(hook, { ...event, other: event.other || null });
	}

	/** `entity` owns the sensor, `other` walked in. Both sides' scripts hear of it. */
	_trigger(hook, event) {
		if (!this.entity.active) return;
		if (event.entity === this.entity) this._call(hook, { trigger: event.entity, other: event.other || null });
		else if (event.other === this.entity) this._call(hook, { trigger: event.entity, other: event.entity });
	}
}

function behaviourClass(module) {
	const Class = module && module.default;
	if (typeof Class !== 'function' || !(Class.prototype instanceof Component)) {
		throw new Error('the file must `export default` a class that extends Behaviour');
	}
	return Class;
}

function importScript(game, src) {
	const load = game.platform.importScript;
	if (!load) throw new Error('this game was made without a way to load scripts');
	if (typeof src !== 'string' || !src) throw new Error('a script needs a "src"');
	return load(src);
}

/** Every script file a manifest names: the global ones and the entities'. */
export function scriptFiles(manifest) {
	const files = new Set(manifest.scripts || []);
	for (const def of manifest.entities || []) {
		const script = def.components && def.components.script;
		for (const file of (script && script.files) || []) if (file && file.src) files.add(file.src);
	}
	return [...files];
}

/**
 * Import a game's scripts before the Game exists, because `registerComponent`
 * at the top of a script fills the registry the Game copies when it is made.
 * A failure here is not reported: whoever uses the file reports it.
 */
export async function preloadScripts(manifest, load) {
	await Promise.allSettled(scriptFiles(manifest).map((src) => load(src)));
}

/** Run the manifest's global scripts (`export default (game) => {}`), before `game.init()`. */
export async function runGlobalScripts(game) {
	const before = defaultRegistry.clone();
	for (const src of game.manifest.scripts || []) {
		try {
			const module = await importScript(game, src);
			if (typeof module.default !== 'function') throw new Error('the file must `export default` a function `(game) => {}`');
			await module.default(game);
		} catch (error) {
			game.reportError(error, `script(${src})`);
		}
	}
	// `registerComponent` and friends fill the shared registry; this game already has its copy.
	if (game.registry === defaultRegistry) return;
	for (const kind of ['components', 'systems', 'actions']) {
		for (const [key, value] of defaultRegistry[kind]) {
			if (before[kind].get(key) !== value) game.registry[kind].set(key, value);
		}
	}
}

export function installScript(registry) {
	registry.registerComponent(ScriptComponent);
}
