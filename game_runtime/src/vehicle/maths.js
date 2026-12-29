// SPDX-FileCopyrightText: 2026 Patch
// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Small vector helpers for the car, from src/car.js of Patch's "Realistic car" block (MIT, see third_party/patch-car/).

/** rad/s to revolutions a minute. */
export const RPM = 60 / (2 * Math.PI);

export const rotate = (q, x, y, z) => {
	const tx = 2 * (q.y * z - q.z * y);
	const ty = 2 * (q.z * x - q.x * z);
	const tz = 2 * (q.x * y - q.y * x);
	return { x: x + q.w * tx + q.y * tz - q.z * ty, y: y + q.w * ty + q.z * tx - q.x * tz, z: z + q.w * tz + q.x * ty - q.y * tx };
};
export const dot = (a, b) => a.x * b.x + a.y * b.y + a.z * b.z;
export const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
