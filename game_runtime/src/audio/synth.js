// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * The built-in sounds: no files, only recipes. A recipe is a list of parts
 * that start `at` seconds in and last `long` seconds:
 *   a tone  { wave, from, to?, at?, long, gain, soft? }       Hz, gliding from -> to
 *   a noise { filter, from, to?, q?, at?, long, gain }        the filter's Hz
 * `soft` is the seconds a tone takes to rise.
 */
const note = (from, at, long, gain = 0.2, wave = 'triangle') => ({ wave, from, at, long, gain });

export const SOUNDS = {
	pickup: [note(988, 0, 0.09, 0.2), note(1319, 0.07, 0.24, 0.22), note(2637, 0.07, 0.16, 0.05, 'sine')],
	checkpoint: [note(659, 0, 0.12), note(880, 0.09, 0.12), note(1319, 0.18, 0.34, 0.24), note(659, 0.18, 0.3, 0.08, 'sine')],
	win: [
		note(523, 0, 0.16), note(659, 0.13, 0.16), note(784, 0.26, 0.16), note(1047, 0.39, 0.9, 0.24),
		note(659, 0.39, 0.9, 0.12), note(784, 0.39, 0.9, 0.12), note(262, 0.39, 0.8, 0.14, 'sine'),
	],
	lose: [note(392, 0, 0.24), note(330, 0.2, 0.24), note(262, 0.4, 0.26), { wave: 'triangle', from: 196, to: 165, at: 0.6, long: 0.8, gain: 0.24 }],
	click: [{ wave: 'sine', from: 1500, to: 900, long: 0.05, gain: 0.16 }, { filter: 'highpass', from: 3500, long: 0.018, gain: 0.05 }],
	countdown: [note(587, 0, 0.2, 0.24), note(294, 0, 0.16, 0.12, 'sine')],
	go: [note(1175, 0, 0.6, 0.24), note(587, 0, 0.5, 0.14), note(1760, 0, 0.3, 0.06, 'sine')],
	hit: [{ wave: 'triangle', from: 260, to: 80, long: 0.2, gain: 0.4 }, { filter: 'lowpass', from: 1800, to: 300, long: 0.14, gain: 0.3 }],
	thud: [{ wave: 'sine', from: 120, to: 48, long: 0.16, gain: 0.5 }, { filter: 'lowpass', from: 700, to: 160, long: 0.12, gain: 0.35 }],
	crash: [
		{ wave: 'sine', from: 105, to: 36, long: 0.34, gain: 0.7 },
		{ filter: 'lowpass', from: 2600, to: 240, long: 0.42, gain: 0.65 },
		{ filter: 'bandpass', from: 2300, to: 1500, q: 5, long: 0.2, gain: 0.35 },
		{ filter: 'highpass', from: 4200, at: 0.05, long: 0.5, gain: 0.07 },
	],
};

/** Seconds from the first sound of a recipe to its last. */
export const lengthOf = (recipe) => Math.max(...recipe.map(({ at = 0, long }) => at + long));

/** Play a recipe into `into`. `rate` raises or lowers it; `volume` scales it. */
export function playRecipe(output, recipe, { volume = 1, rate = 1, into = output.effects } = {}) {
	const { context } = output;
	const now = context.currentTime + 0.005;
	const bus = context.createGain();
	bus.gain.value = volume;
	bus.connect(into);
	let last = null;
	let lastEnd = 0;
	for (const part of recipe) {
		const start = now + (part.at || 0) / rate;
		const end = start + part.long / Math.sqrt(rate);
		const level = context.createGain();
		// Up in a moment, then away evenly to the ear.
		level.gain.setValueAtTime(0.0001, start);
		level.gain.exponentialRampToValueAtTime(part.gain, start + (part.soft || 0.006));
		level.gain.exponentialRampToValueAtTime(0.0001, end);
		level.connect(bus);
		let source;
		let pitch;
		if (part.wave) {
			source = context.createOscillator();
			source.type = part.wave;
			pitch = source.frequency;
			source.connect(level);
		} else {
			source = context.createBufferSource();
			source.buffer = output.noise;
			source.loop = true;
			const filter = context.createBiquadFilter();
			filter.type = part.filter;
			filter.Q.value = part.q || 0.7;
			pitch = filter.frequency;
			source.connect(filter).connect(level);
		}
		pitch.setValueAtTime(part.from * rate, start);
		if (part.to) pitch.exponentialRampToValueAtTime(part.to * rate, end);
		if (part.wave) source.start(start);
		else source.start(start, Math.random());
		source.stop(end + 0.02);
		if (end >= lastEnd) {
			last = source;
			lastEnd = end;
		}
	}
	if (last) last.onended = () => bus.disconnect();
}
