// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { System } from '../core/system.js';
import { impactOf } from '../gameplay/impact.js';
import { recall } from '../ui/store.js';
import { EngineSound } from './engine.js';
import { GESTURES, Output, allowsSound, currentContext, openContext } from './output.js';
import { SOUNDS, playRecipe } from './synth.js';

/** The same sound again within this many seconds is one sound: a stack of boxes falling is not forty crashes. */
const APART = 0.045;
const FILE = /\.[a-z0-9]{2,5}$/i;

/** Everything the game sounds like. Silent until the player's first click, key or touch: browsers insist. */
export class AudioSystem extends System {
	static id = 'audio';
	static order = 300;
	static headless = false;
	static runsWhenPaused = true;

	constructor(game) {
		super(game);
		const settings = (game.manifest.settings && game.manifest.settings.audio) || {};
		this._volume = Math.min(1, Math.max(0, recall(game, 'volume') ?? settings.volume ?? 0.8));
		this.output = null;
		this._files = new Map();
		this._last = new Map();
		this._waiting = [];
		this._engine = null;
		this._stops = [];
		this._abort = null;
	}

	/** 0..1, the player's own setting. */
	get volume() {
		return this._volume;
	}

	init() {
		if (typeof window === 'undefined') return;
		const { game } = this;
		this._abort = new AbortController();
		const { signal } = this._abort;
		for (const name of GESTURES) window.addEventListener(name, (event) => this._unlock(event), { signal, capture: true, passive: true });
		document.addEventListener('visibilitychange', () => this._hush(), { signal });
		// A restart comes after the first click: sound is allowed already.
		if (currentContext()) this._connect(currentContext());
		this._stops.push(
			game.on('collision', (event) => this._impact(event)),
			game.on('vehicle_land', ({ entity, speed }) => {
				if (entity === game.player) this.play('thud', { volume: Math.min(1, 0.2 + speed / 12), rate: 0.9 });
			}),
			game.on('state', ({ state }) => {
				if (state === 'won') this.play('win');
				else if (state === 'lost') this.play('lose');
			}),
		);
	}

	/** Play a built-in sound, one given to `load`, or a file of the game's folder by name. */
	play(name, { volume = 1, rate = 1 } = {}) {
		if (!name) return;
		const recipe = this._files.has(name) ? null : SOUNDS[name];
		if (!recipe && !this._files.has(name) && !FILE.test(name)) {
			this.game.reportError(new Error(`audio: no sound "${name}" (${Object.keys(SOUNDS).join(', ')}, or a file)`), 'audio');
			return;
		}
		if (!this._speaks()) return;
		const now = this.output.context.currentTime;
		if (now - (this._last.get(name) ?? -1) < APART) return;
		this._last.set(name, now);
		if (recipe) playRecipe(this.output, recipe, { volume, rate });
		else this._buffer(name).then((buffer) => buffer && this.output && this.playBuffer(buffer, { volume, rate, into: this.output.effects }));
	}

	/** Fetch a sound file and keep it under `name`. `url` is a file of the game's folder. */
	load(name, url = name) {
		if (!this._files.has(name)) this._files.set(name, this._fetch(name, url));
		return this._files.get(name).then((buffer) => !!buffer);
	}

	/** 0 is silent, 1 as loud as the game gets. */
	setVolume(volume) {
		this._volume = Math.min(1, Math.max(0, Number(volume) || 0));
		if (this.output) this.output.glide(this.output.master.gain, this._volume);
	}

	/** Call `fn(output)` as soon as sound is possible; at once if it already is. */
	whenReady(fn) {
		if (this.output) fn(this.output);
		else this._waiting.push(fn);
	}

	/** Start a buffer. Returns the playing source; `into` is where it goes. */
	playBuffer(buffer, { volume = 1, rate = 1, loop = false, into }) {
		const { context } = this.output;
		const source = context.createBufferSource();
		source.buffer = buffer;
		source.loop = loop;
		source.playbackRate.value = rate;
		const gain = context.createGain();
		gain.gain.value = volume;
		source.connect(gain).connect(into);
		source.onended = () => gain.disconnect();
		source.start();
		return source;
	}

	/** The decoded file for a name, or null if it cannot be had (already reported). */
	buffer(name) {
		return this._buffer(name);
	}

	update() {
		if (!this.output) return;
		const { game, output } = this;
		const { player, input } = game;
		const playing = game.state === 'playing';
		// The scene falls silent in a pause; the end of a game leaves its music on.
		output.glide(output.world.gain, game.state === 'paused' ? 0 : 1, 0.05);
		const vehicle = player && player.active ? player.get('vehicle') : null;
		if (vehicle && !this._engine) this._engine = new EngineSound(output);
		if (this._engine) this._engine.update(vehicle, vehicle ? vehicle.throttle ?? (input ? input.axis('throttle') : 0) : 0, playing && !!vehicle);
		this._listen();
	}

	snapshot() {
		return { volume: this._volume, running: !!this.output && this.output.context.state === 'running' };
	}

	dispose() {
		if (this._abort) this._abort.abort();
		for (const stop of this._stops) stop();
		if (this._engine) this._engine.dispose();
		if (this.output) this.output.dispose();
		this.output = this._engine = null;
	}

	// --- Internals
	/** The player clicked, pressed or tapped: the only place a context is made. Later ones wake it if a phone call put it to sleep. */
	_unlock(event) {
		if (this.output && this.output.context.state === 'running') return;
		if (!allowsSound(event)) return;
		const context = openContext();
		if (!context) return;
		if (context.state !== 'running' && !document.hidden) context.resume().catch(() => {});
		this._connect(context);
	}

	/** From here on this game can be heard: first whoever waited for it. */
	_connect(context) {
		if (this.output) return;
		this.output = new Output(context, this._volume);
		for (const fn of this._waiting.splice(0)) {
			try {
				fn(this.output);
			} catch (error) {
				this.game.reportError(error, 'audio');
			}
		}
	}

	/** A context that has just been asked to start still takes orders; a page in the background takes none. */
	_speaks() {
		return !!this.output && !document.hidden;
	}

	_hush() {
		const context = currentContext();
		if (!context || !this.output) return;
		const change = document.hidden ? context.suspend() : context.resume();
		change.catch(() => {});
	}

	_buffer(name) {
		if (!this._files.has(name)) this._files.set(name, this._fetch(name, name));
		return this._files.get(name);
	}

	async _fetch(name, url) {
		try {
			const response = await fetch(new URL(url, this.game.platform.baseUrl || document.baseURI));
			if (!response.ok) throw new Error(`status ${response.status}`);
			// Decoding needs no permission to speak, so files are ready before the first click.
			return await new OfflineAudioContext(1, 1, 44100).decodeAudioData(await response.arrayBuffer());
		} catch (error) {
			this.game.reportError(new Error(`audio: "${url}" could not be loaded (${error.message})`), `sound:${name}`);
			return null;
		}
	}

	/** Every contact is told from both sides; the player's side counts, or the rate limit keeps one. */
	_impact(event) {
		if (!this.output) return;
		const { player, camera } = this.game;
		if (event.other && event.other === player) return;
		const hit = impactOf(event);
		if (hit < 0.04) return;
		let near = 1;
		if (event.entity !== player && camera) near = 1 / (1 + event.entity.object3d.getWorldPosition(here).distanceTo(camera.active.position) / 12);
		const heavy = event.entity.has('vehicle') && hit > 0.12;
		this.play(heavy ? 'crash' : 'thud', { volume: Math.min(1, 0.25 + hit) * near, rate: 1.15 - 0.4 * hit });
	}

	/** The ears are where the camera is. */
	_listen() {
		const camera = this.game.camera?.active;
		if (!camera) return;
		const { listener } = this.output.context;
		camera.getWorldPosition(here);
		camera.getWorldDirection(ahead);
		above.set(0, 1, 0).applyQuaternion(camera.quaternion);
		if (listener.positionX) {
			for (const [param, value] of [
				[listener.positionX, here.x], [listener.positionY, here.y], [listener.positionZ, here.z],
				[listener.forwardX, ahead.x], [listener.forwardY, ahead.y], [listener.forwardZ, ahead.z],
				[listener.upX, above.x], [listener.upY, above.y], [listener.upZ, above.z],
			]) param.value = value;
		} else {
			// Firefox
			listener.setPosition(here.x, here.y, here.z);
			listener.setOrientation(ahead.x, ahead.y, ahead.z, above.x, above.y, above.z);
		}
	}
}

const here = new THREE.Vector3();
const ahead = new THREE.Vector3();
const above = new THREE.Vector3();
