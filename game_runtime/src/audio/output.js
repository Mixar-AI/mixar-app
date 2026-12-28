// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * The page's one AudioContext. Browsers allow a handful and let none speak
 * before a click or a key, so it is made on the first of those and kept for
 * every later run of the game. That it exists means the player has allowed sound.
 */
let shared = null;

/** The events in which a browser may let a page speak. */
export const GESTURES = ['pointerdown', 'keydown', 'touchend', 'click'];

/**
 * Whether the player's event in hand allows sound. Not every one does: Escape,
 * Shift alone, a finger that has only just come down and an event made by a
 * script do not, and a context made in one of those stays silent while the
 * browser logs a warning for every sound started in it.
 */
export function allowsSound(event, { userActivation } = globalThis.navigator || {}) {
	return userActivation ? userActivation.isActive : !!event && event.isTrusted === true;
}

export function openContext() {
	if (shared || typeof window === 'undefined') return shared;
	const Context = window.AudioContext || window.webkitAudioContext;
	if (Context) shared = new Context({ latencyHint: 'interactive' });
	return shared;
}

export const currentContext = () => shared;

/**
 * The mixing desk of one game: `effects` for one-shots and menus, `world` for
 * what belongs to the scene and falls silent in a pause; both into the volume
 * and a limiter, so that ten crashes at once are loud but never distorted.
 */
export class Output {
	constructor(context, volume) {
		this.context = context;
		this.limiter = context.createDynamicsCompressor();
		this.limiter.threshold.value = -12;
		this.limiter.ratio.value = 8;
		this.limiter.attack.value = 0.004;
		this.limiter.release.value = 0.2;
		this.master = context.createGain();
		this.master.gain.value = volume;
		this.effects = context.createGain();
		this.world = context.createGain();
		this.effects.connect(this.master);
		this.world.connect(this.master);
		this.master.connect(this.limiter);
		this.limiter.connect(context.destination);
	}

	/** Move a level without a click. */
	glide(param, value, time = 0.03) {
		param.setTargetAtTime(value, this.context.currentTime, time);
	}

	/** Two seconds of white noise, for everything that hisses. */
	get noise() {
		if (!this._noise) {
			const { sampleRate } = this.context;
			this._noise = this.context.createBuffer(1, sampleRate * 2, sampleRate);
			const data = this._noise.getChannelData(0);
			for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
		}
		return this._noise;
	}

	/** A looping noise through one filter, silent until its gain is raised. */
	hiss(type, frequency, q, into = this.world) {
		const source = this.context.createBufferSource();
		source.buffer = this.noise;
		source.loop = true;
		const filter = this.context.createBiquadFilter();
		filter.type = type;
		filter.frequency.value = frequency;
		filter.Q.value = q;
		const gain = this.context.createGain();
		gain.gain.value = 0;
		source.connect(filter).connect(gain).connect(into);
		source.start(0, Math.random());
		return { source, filter, gain };
	}

	dispose() {
		this.master.disconnect();
		this.limiter.disconnect();
	}
}
