// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Quality presets, the first guess from the GPU's name, and the one step down when frames are slow. No three.js here.

export const PRESETS = {
	low: { name: 'low', pixelRatio: 1, samples: 0, shadowMapSize: 1024, shadowRadius: 1, bloom: false },
	medium: { name: 'medium', pixelRatio: 1.5, samples: 4, shadowMapSize: 2048, shadowRadius: 2, bloom: true },
	high: { name: 'high', pixelRatio: 2, samples: 4, shadowMapSize: 4096, shadowRadius: 3, bloom: true },
};

const ORDER = ['low', 'medium', 'high'];

export const lower = (name) => ORDER[Math.max(0, ORDER.indexOf(name) - 1)];

/** `hint`: { backend, gpu (lower-case adapter text), cores, memoryGb|null, mobile }. */
export function presetFromHint(hint) {
	const { gpu = '', backend, cores = 0, memoryGb = null, mobile = false } = hint || {};
	if (/swiftshader|llvmpipe|software|basic render/.test(gpu)) return 'low';
	if (mobile) return backend === 'webgpu' ? 'medium' : 'low';
	let name = backend === 'webgpu' ? 'high' : 'medium';
	if (/nvidia|geforce|rtx|radeon rx|apple/.test(gpu)) name = 'high';
	else if (/intel(?!.*arc)|uhd|iris|mali|adreno|powervr/.test(gpu)) name = 'medium';
	if ((memoryGb !== null && memoryGb <= 4) || (cores > 0 && cores <= 4)) name = lower(name);
	return name;
}

/** The manifest's `quality`, or the guess for `auto`. */
export function resolvePreset(quality, hint) {
	return PRESETS[quality] || PRESETS[presetFromHint(hint)];
}

/**
 * Watches frame times and says, once, that they are too slow. It skips the
 * first frames (shaders still compiling) and gaps (a hidden tab, a debugger).
 */
export class FrameMonitor {
	constructor({ skip = 60, sample = 120, slowMs = 24, gapMs = 250 } = {}) {
		this.skip = skip;
		this.sample = sample;
		this.slowMs = slowMs;
		this.gapMs = gapMs;
		this.done = false;
		this._seen = 0;
		this._times = [];
	}

	/** Returns true on the frame that settles it as slow. */
	add(ms) {
		if (this.done || !(ms > 0) || ms > this.gapMs) return false;
		this._seen += 1;
		if (this._seen <= this.skip) return false;
		this._times.push(ms);
		if (this._times.length < this.sample) return false;
		this.done = true;
		// The 75th percentile ignores the odd long frame.
		const sorted = this._times.sort((a, b) => a - b);
		return sorted[Math.floor(sorted.length * 0.75)] > this.slowMs;
	}
}
