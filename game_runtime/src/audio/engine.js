// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const smooth = (low, high, value) => {
	const t = clamp((value - low) / (high - low), 0, 1);
	return t * t * (3 - 2 * t);
};

/**
 * What an engine at `rpm` sounds like with the throttle at `load` (0..1).
 * A four-cylinder engine fires twice a turn: that is `pitch`, in Hz. Load and
 * revs open the filter; off the throttle it is darker and quieter, never silent.
 */
export function engineMix(rpm, load, topRpm = 7000) {
	const revs = clamp(rpm / topRpm, 0, 1.15);
	const pull = clamp(load, 0, 1);
	return {
		pitch: (Math.max(rpm, 500) / 60) * 2,
		cutoff: 240 + 1100 * revs + (300 + 1500 * revs) * pull,
		level: (0.1 + 0.1 * revs) * (0.55 + 0.45 * pull),
		breath: 0.012 + 0.05 * revs * pull,
	};
}

/**
 * How much the tyres squeal, 0..1. The vehicle's `slip` is how far its worst
 * tyre is along the grip curve: at 1 it holds all it can, past that it slides.
 * A tyre starts to sing just before it lets go, and a parked car never does.
 */
export function slideOf(vehicle) {
	if (!vehicle || typeof vehicle.slip !== 'number') return 0;
	return smooth(0.95, 2.6, vehicle.slip) * smooth(1.5, 7, Math.abs(vehicle.speed || 0));
}

/** Where the revs end for a vehicle that says so. */
export const redlineOf = (vehicle) => (vehicle && vehicle.revs && vehicle.revs.redline) || 7000;

/** The strengths of the first harmonics: rounder than a sawtooth, which is what makes a synthetic engine rasp. */
const HARMONICS = [0, 1, 0.62, 0.4, 0.34, 0.2, 0.16, 0.1, 0.08, 0.05, 0.04, 0.03];

/** The sound of the player's vehicle: engine, tyres, and the road going by. */
export class EngineSound {
	constructor(output) {
		this.output = output;
		const { context } = output;
		const wave = context.createPeriodicWave(new Float32Array(HARMONICS.length), Float32Array.from(HARMONICS));
		this.out = context.createGain();
		this.out.gain.value = 0;
		this.out.connect(output.world);
		this.filter = context.createBiquadFilter();
		this.filter.type = 'lowpass';
		this.filter.frequency.value = 400;
		this.filter.Q.value = 0.8;
		this.filter.connect(this.out);
		// The firing note, a copy a hair out of tune, the crank below it and the valves above.
		this.layers = [[1, 0.5, 0], [1.004, 0.34, 7], [0.5, 0.5, 0], [2, 0.1, -5]].map(([ratio, level, detune]) => {
			const source = context.createOscillator();
			if (ratio === 0.5) source.type = 'triangle';
			else source.setPeriodicWave(wave);
			source.detune.value = detune;
			const gain = context.createGain();
			gain.gain.value = level;
			source.connect(gain).connect(this.filter);
			source.start();
			return { source, ratio };
		});
		// The beat of single cylinders, strongest at idle.
		this.beat = context.createOscillator();
		this.beatDepth = context.createGain();
		this.beatDepth.gain.value = 0;
		this.beat.connect(this.beatDepth).connect(this.out.gain);
		this.beat.start();
		this.breath = output.hiss('bandpass', 900, 0.6);
		this.tyres = output.hiss('bandpass', 1500, 2.2);
		this.road = output.hiss('lowpass', 420, 0.5);
	}

	/** Once a frame. `on`: false fades it all out (paused, over, no vehicle). */
	update(vehicle, throttle, on) {
		const { output } = this;
		const speed = Math.abs((vehicle && vehicle.speed) || 0);
		const turning = on && vehicle && typeof vehicle.rpm === 'number' && vehicle.rpm > 0;
		const top = redlineOf(vehicle);
		const mix = engineMix(turning ? vehicle.rpm : 800, throttle, top);
		for (const { source, ratio } of this.layers) output.glide(source.frequency, mix.pitch * ratio, 0.025);
		output.glide(this.beat.frequency, mix.pitch / 2, 0.025);
		output.glide(this.filter.frequency, mix.cutoff, 0.05);
		output.glide(this.out.gain, turning ? mix.level : 0, 0.06);
		output.glide(this.beatDepth.gain, turning ? mix.level * 0.25 * (1 - smooth(0.14, 0.7, vehicle.rpm / top)) : 0, 0.06);
		output.glide(this.breath.gain.gain, turning ? mix.breath : 0, 0.06);
		output.glide(this.breath.filter.frequency, 500 + mix.pitch * 5, 0.05);
		const slide = on ? slideOf(vehicle) : 0;
		output.glide(this.tyres.gain.gain, slide * 0.2, 0.05);
		output.glide(this.tyres.filter.frequency, 1150 + 500 * slide + speed * 6, 0.08);
		output.glide(this.road.gain.gain, on ? 0.12 * smooth(2, 50, speed) : 0, 0.1);
		output.glide(this.road.filter.frequency, 260 + speed * 14, 0.1);
	}

	dispose() {
		for (const { source } of [...this.layers, { source: this.beat }, this.breath, this.tyres, this.road]) source.stop();
		this.out.disconnect();
	}
}
