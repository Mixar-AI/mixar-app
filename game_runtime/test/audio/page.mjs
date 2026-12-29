// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// As much of a browser as the audio package uses, with a sound output that can be asked what is heard.

import { install as installAudio } from '../../src/audio/index.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';

/** Every context made in this file: `{ allowed }`, whether a gesture was in hand. */
export const made = [];
/** Every source started. */
export const started = [];
export const activation = { isActive: false };
let now = 0;

const param = () => ({ value: 0, setTargetAtTime() {}, setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} });
const node = () => {
	const own = {
		to: null,
		stopAt: Infinity,
		connect: (to) => (own.to = to),
		disconnect: () => (own.to = null),
		start: () => started.push(own),
		stop: (at = now) => (own.stopAt = at),
		setPeriodicWave() {},
	};
	for (const name of ['gain', 'frequency', 'Q', 'detune', 'playbackRate', 'threshold', 'ratio', 'attack', 'release', 'knee', 'pan', 'positionX', 'positionY', 'positionZ', 'forwardX', 'forwardY', 'forwardZ', 'upX', 'upY', 'upZ']) own[name] = param();
	return own;
};
const speakers = node();

class FakeContext {
	constructor() {
		made.push({ allowed: activation.isActive });
		Object.assign(this, { state: 'suspended', sampleRate: 100, destination: speakers, listener: node(), resumes: 0 });
		for (const kind of ['Gain', 'Oscillator', 'BufferSource', 'BiquadFilter', 'DynamicsCompressor', 'Panner', 'StereoPanner', 'WaveShaper']) this[`create${kind}`] = node;
	}
	get currentTime() {
		return now;
	}
	createPeriodicWave() {
		return {};
	}
	createBuffer(_channels, length) {
		return { getChannelData: () => new Float32Array(length) };
	}
	resume() {
		this.resumes += 1;
		this.state = 'running';
		return Promise.resolve();
	}
	suspend() {
		this.state = 'suspended';
		return Promise.resolve();
	}
}

/** How many sources can be heard now: started, not stopped, and connected all the way to the speakers. */
export function heard() {
	return started.filter((source) => {
		let at = source;
		while (at && at !== speakers) at = at.to;
		return source.stopAt > now && at === speakers;
	}).length;
}

export function open() {
	globalThis.window ??= Object.assign(new EventTarget(), { AudioContext: FakeContext });
	globalThis.document ??= Object.assign(new EventTarget(), { hidden: false, baseURI: 'https://game.test/' });
	Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { userActivation: activation } });
	started.length = 0;
}

/** The player presses something. `isActive`: whether the browser takes it for leave to speak. */
export function press(name, isActive) {
	activation.isActive = isActive;
	window.dispatchEvent(new Event(name));
	activation.isActive = false;
}

/** Let `seconds` go by, for mocked timers and the context's clock alike. */
export function wait(timers, seconds) {
	for (let left = Math.round(seconds * 100); left > 0; left--) {
		now += 0.01;
		timers.tick(10);
	}
}

/** A game with nothing but sound in it, played from its start. */
export async function play(entities = [], more = {}) {
	const registry = new Registry();
	installAudio(registry);
	const game = new Game({ format: 'mixar.game/1', entities, ...more }, { registry, platform: { storage: null } });
	await game.init();
	game.start();
	return game;
}
