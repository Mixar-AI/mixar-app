// SPDX-FileCopyrightText: 2026 Patch
// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// How tyres grip. Ported from src/car.js of Patch's "Realistic car" block (https://git.patch.gg/patch/car.git @ 96d732c,
// MIT; notices in third_party/patch-car/). The curve follows Godot-Advanced-Vehicle by Dechode (MIT). Dirt, sand, snow and
// ice are Mixar's.

/**
 * How each surface grips. `mu` is peak friction, `alpha` and `kappa` the slip angle (rad) and slip ratio at that peak,
 * `falloff` what's left at huge slip, and `scrub` how much harder a tyre going sideways, well past its peak, drags: it
 * ploughs what's under it, so a slide dies. `rough` is how uneven it is, in metres, felt through the springs like any
 * other bump.
 */
export const SURFACES = {
	tarmac: { mu: 1.2, alpha: 0.13, kappa: 0.11, falloff: 0.82, scrub: 0.3, rolling: 0.012, rough: 0.001 },
	gravel: { mu: 0.86, alpha: 0.24, kappa: 0.2, falloff: 0.9, scrub: 0.4, rolling: 0.03, rough: 0.016 },
	grass: { mu: 0.66, alpha: 0.28, kappa: 0.24, falloff: 0.85, scrub: 0.45, rolling: 0.05, rough: 0.024 },
	dirt: { mu: 0.8, alpha: 0.22, kappa: 0.18, falloff: 0.88, scrub: 0.4, rolling: 0.025, rough: 0.012 },
	sand: { mu: 0.6, alpha: 0.3, kappa: 0.28, falloff: 0.92, scrub: 0.6, rolling: 0.1, rough: 0.02 },
	snow: { mu: 0.42, alpha: 0.26, kappa: 0.2, falloff: 0.85, scrub: 0.3, rolling: 0.035, rough: 0.008 },
	ice: { mu: 0.18, alpha: 0.14, kappa: 0.1, falloff: 0.7, scrub: 0.05, rolling: 0.012, rough: 0 },
};

/** Smooth noise from about -1 to 1, the same at the same place every time. */
function lumpy(x, z) {
	const ix = Math.floor(x);
	const iz = Math.floor(z);
	const fx = x - ix;
	const fz = z - iz;
	const at = (i, j) => {
		const n = Math.sin(i * 127.1 + j * 311.7) * 43758.5453;
		return (n - Math.floor(n)) * 2 - 1;
	};
	const u = fx * fx * (3 - 2 * fx);
	const v = fz * fz * (3 - 2 * fz);
	return (at(ix, iz) * (1 - u) + at(ix + 1, iz) * u) * (1 - v) + (at(ix, iz + 1) * (1 - u) + at(ix + 1, iz + 1) * u) * v;
}

/** The small unevenness of a surface, as a share of its `rough`: long swells, and shorter ones on top. Nothing short enough to rattle. */
export const unevenAt = (x, z) => lumpy(x / 6, z / 6) * 0.75 + lumpy(x / 2.4 + 40, z / 2.4) * 0.25;

/**
 * How much of a tyre's peak force it makes at a slip of `s`, where 1 is the peak: it builds, peaks at 1, and lets go down
 * to `falloff`. A Pacejka curve with its shape factor worked out from the falloff, so it's set by things you can picture.
 */
export function slipCurve(s, falloff) {
	const C = (Math.PI - Math.asin(falloff)) / (Math.PI / 2);
	const B = Math.tan(Math.PI / (2 * C));
	return Math.sin(C * Math.atan(B * s));
}
