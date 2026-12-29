// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

// Angles: a heading is the compass angle of a direction, 0 along +Z and growing to the left (towards +X), as `steer`.

export const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

/** The share of the way to go in `dt` seconds at `rate` per second, the same at any frame rate. */
export const ease = (rate, dt) => 1 - Math.exp(-rate * dt);

export function smoothstep(value, low, high) {
	const t = clamp((value - low) / (high - low), 0, 1);
	return t * t * (3 - 2 * t);
}

export function wrapAngle(angle) {
	const turn = Math.PI * 2;
	return angle - turn * Math.floor((angle + Math.PI) / turn);
}

/** The unit direction of a heading, tipped up by `pitch`. */
export function directionOf(heading, pitch = 0, target = new THREE.Vector3()) {
	const flat = Math.cos(pitch);
	return target.set(Math.sin(heading) * flat, Math.sin(pitch), Math.cos(heading) * flat);
}

/**
 * `fov` is meant for a landscape screen. On a narrower one the vertical angle
 * opens up so that about as much still fits across.
 */
export function fitFov(fov, aspect, narrowest = 1.25) {
	if (!(aspect > 0) || aspect >= narrowest) return fov;
	const across = Math.tan(THREE.MathUtils.degToRad(fov) / 2) * narrowest;
	return Math.min(Math.max(fov, 90), THREE.MathUtils.radToDeg(2 * Math.atan(across / aspect)));
}

/** How far back a chase camera sits and how wide it looks at a speed in m/s: a fast car should look fast. */
export function chaseFeel(speed, fov) {
	const fast = smoothstep(Math.abs(speed), 6, 45);
	return { stretch: 1 + 0.12 * fast, fov: fov + 14 * fast };
}

/** The distance and height that frame a target of this size from behind. */
export function chaseFrame({ length, height }) {
	return { distance: clamp(length * 1.15 + 1.5, 2.5, 60), height: clamp(height * 0.9 + 0.9, 1, 30) };
}

/**
 * Follows a height: moves with the target's own climb first and then eases
 * what is left, so bumps are smoothed but a long hill leaves nothing behind.
 */
export class HeightFollower {
	constructor() {
		this.value = 0;
		this.snap(0);
	}
	snap(height) {
		this.value = this._last = height;
		this._climb = 0;
	}
	follow(height, dt, rate = 8) {
		if (dt <= 0) return this.value;
		this._climb += ((height - this._last) / dt - this._climb) * ease(6, dt);
		this._last = height;
		this.value += this._climb * dt;
		this.value += (height - this.value) * ease(rate, dt);
		return this.value;
	}
}

/** Shake as a decaying `trauma` of 0..1; what the eye sees grows with its square. Returns small [pitch, yaw, roll] angles. */
export class Shake {
	constructor() {
		this.trauma = 0;
		this._time = 0;
	}
	add(amount) {
		this.trauma = clamp(this.trauma + amount, 0, 1);
	}
	update(dt) {
		this.trauma = Math.max(0, this.trauma - 1.7 * dt);
		this._time += dt;
		const t = this._time;
		const size = this.trauma * this.trauma;
		if (size === 0) return [0, 0, 0];
		return [
			size * 0.026 * (Math.sin(t * 61) + 0.6 * Math.sin(t * 97 + 1)),
			size * 0.022 * (Math.sin(t * 53 + 2) + 0.6 * Math.sin(t * 89 + 4)),
			size * 0.034 * Math.sin(t * 47 + 5),
		];
	}
}
