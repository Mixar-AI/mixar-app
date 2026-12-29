// SPDX-FileCopyrightText: 2026 Patch
// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The numbers a car is made of. DEFAULTS and the rally preset come from src/car.js and src/vireo.js of Patch's "Realistic
// car" block (https://git.patch.gg/patch/car.git @ 96d732c, MIT; notices in third_party/patch-car/). The other presets, the
// last three defaults and the fitting are Mixar's.

/** A sensible car, for anything a preset or `tune` doesn't say. */
export const DEFAULTS = {
	mass: 1200,
	comHeight: 0.52, // Centre of mass above the ground, m
	frontWeight: 0.52,
	// Suspension
	travel: 0.26, // m, full length of the spring's stroke
	rest: 0.55, // How far through its travel it sits, loaded: more than half means plenty of droop
	hertz: [1.9, 1.75], // Ride frequency, front and rear
	damping: [0.42, 0.42], // Damping ratio
	bump: 0.7, // Bump and rebound as a share of it
	rebound: 1.35,
	antiRoll: [0.45, 0.25], // Anti-roll bar, as a share of the spring rate
	// Tyres
	tyreGive: 0.025, // s the tyre's own spring takes to pass a sudden change on to the damper
	gripScale: 1,
	loadSensitivity: 0.13,
	relaxation: 0.35, // m rolled before a change of slip angle is fully felt
	wheelInertia: 1.1,
	// Steering
	lock: 0.6, // rad
	steerRate: 3.6, // Lock to lock takes 2 / this, in s
	// Engine and gears
	torque: 340,
	torqueCurve: [[1000, 0.62], [2500, 0.86], [4500, 1], [6000, 0.97], [7200, 0.74]],
	idle: 1100,
	redline: 7200,
	launch: 3400, // The rpm the clutch slips at, pulling away
	engineInertia: 0.16,
	engineBrake: 0.018, // Nm per rpm with the throttle shut
	gears: [3.42, 2.26, 1.68, 1.29, 1.03],
	reverse: 3.3,
	finalDrive: 3.9,
	shiftTime: 0.16,
	efficiency: 0.9,
	frontDrive: 0.4, // Share of drive to the front: 0 is rear drive, 1 front drive
	limitedSlip: 900, // Nm per rad/s a differential resists wheels at different speeds, up to diffLimit
	diffLimit: 500,
	// Brakes
	brakeTorque: 2900, // Nm, all four wheels together
	brakeFront: 0.62,
	handbrakeTorque: 3200,
	handbrakeDrag: 0.3, // How much of the foot brake comes on with the handbrake, so holding it stops the car
	coastBrake: 0.08, // How much of it the engine's worth with nothing pressed below coastSpeed, or rolling against the gear
	coastSpeed: 5, // m/s
	// Air
	dragArea: 0.72, // Drag coefficient times frontal area, m²
	downforce: 0, // N per (m/s)², pressing the car down as it goes faster
	// Assists
	assists: true, // ABS, traction control, steering that stops at the tyres' limit, a little countersteer
	stability: 0, // 0 to 1: how firmly the car is turned to go where it's steered, rather than spinning
	airLevel: 0, // 0 to 1: how firmly it's levelled while it's in the air, so jumps land on the wheels
};

export const PRESETS = {
	/** A quick road car, four-wheel drive sent rearwards. */
	sport: {
		mass: 1300, comHeight: 0.48, frontWeight: 0.5, hertz: [1.9, 1.8], torque: 430, frontDrive: 0.35,
		gears: [3.2, 2.15, 1.6, 1.25, 1], finalDrive: 3.9, brakeTorque: 4800, handbrakeTorque: 3400, gripScale: 1.05,
		downforce: 0.4, stability: 0.25, airLevel: 0.3,
	},
	/** Patch's Vireo: a short, light Group B-style car with a lot of power, soft and happy to slide. */
	rally: {
		mass: 1100, comHeight: 0.5, frontWeight: 0.47, rest: 0.5, hertz: [1.4, 1.35], damping: [0.4, 0.4], antiRoll: [0.26, 0.1],
		torque: 450, frontDrive: 0.36, gears: [3.1, 2.15, 1.65, 1.3, 1.05], finalDrive: 4.1, brakeTorque: 4500, brakeFront: 0.58,
		handbrakeTorque: 3300, lock: 0.56, airLevel: 0.2,
	},
	/** Heavy, slow to go, to stop and to turn. */
	truck: {
		mass: 6000, comHeight: 0.75, frontWeight: 0.45, travel: 0.32, hertz: [1.7, 1.8], damping: [0.5, 0.5], antiRoll: [0.7, 0.6],
		torque: 1150, torqueCurve: [[700, 0.7], [1200, 1], [2200, 0.98], [3000, 0.8]], idle: 650, redline: 3000, launch: 1500,
		engineInertia: 0.9, engineBrake: 0.12, gears: [5.2, 3.5, 2.4, 1.7, 1.25, 1], reverse: 5, finalDrive: 3.6, shiftTime: 0.3,
		frontDrive: 0, wheelInertia: 6, brakeTorque: 13000, handbrakeTorque: 12000, dragArea: 4, lock: 0.62, steerRate: 2.4,
		gripScale: 0.85, limitedSlip: 3000, diffLimit: 2500, stability: 0.35, airLevel: 0.3,
	},
	/** Light, low, stiff and instant, with not much top speed. */
	kart: {
		mass: 260, comHeight: 0.26, frontWeight: 0.45, travel: 0.2, hertz: [3.4, 3.4], damping: [0.6, 0.6], antiRoll: [0.3, 0.3],
		torque: 62, torqueCurve: [[1500, 0.8], [4000, 1], [8000, 1], [11000, 0.8]], idle: 1600, redline: 11000, launch: 6000,
		engineInertia: 0.012, engineBrake: 0.0016, gears: [3.4, 2.3, 1.7], reverse: 4, finalDrive: 6.4, shiftTime: 0.08,
		frontDrive: 0, wheelInertia: 0.35, brakeTorque: 1100, brakeFront: 0.5, handbrakeTorque: 800, limitedSlip: 250, diffLimit: 120,
		dragArea: 0.55, lock: 0.5, steerRate: 5.5, gripScale: 1.2, relaxation: 0.2, coastSpeed: 3, stability: 0.35, airLevel: 0.4,
	},
	/** For somebody who has never driven a game car: grips, turns at once, doesn't spin and lands on its wheels. */
	arcade: {
		mass: 1200, comHeight: 0.4, frontWeight: 0.5, hertz: [2.1, 2.1], damping: [0.55, 0.55], antiRoll: [0.5, 0.5],
		torque: 520, frontDrive: 0.5, gears: [3, 2.05, 1.55, 1.25], finalDrive: 4.3, shiftTime: 0.08, brakeTorque: 6500, handbrakeTorque: 3600,
		gripScale: 1.35, loadSensitivity: 0.06, relaxation: 0.22, lock: 0.62, steerRate: 5.5, downforce: 1.6, coastBrake: 0.14, coastSpeed: 9,
		stability: 0.8, airLevel: 0.9,
	},
};

/** What the solid part of a car can be: "car" has a cabin shorter and narrower than the rest, "box" is as long and wide at the top. */
export const SHELLS = ['car', 'box'];
/** The one a preset has when nobody says. */
export const shellOf = (preset) => (preset === 'truck' ? 'box' : 'car');

const isNumber = (value) => typeof value === 'number' && Number.isFinite(value);

/** Is `value` the same kind of thing as this default? One wrong number and the whole car is nowhere. */
function fits(value, like) {
	if (!Array.isArray(like)) return typeof like === 'number' ? isNumber(value) : typeof value === typeof like;
	if (!Array.isArray(value) || !value.length) return false;
	if (Array.isArray(like[0])) return value.every((point) => Array.isArray(point) && point.length === 2 && point.every(isNumber));
	return value.every(isNumber) && (like === DEFAULTS.gears || value.length === like.length);
}

/** The entries of a `tune` prop that can be used, and what's wrong with the others: `{ tune, problems }`. */
export function readTune(given) {
	const tune = {};
	const problems = [];
	for (const [key, value] of Object.entries(given || {})) {
		if (value === null || value === undefined) continue;
		if (!Object.hasOwn(DEFAULTS, key)) problems.push(`there is no "${key}" to tune (${Object.keys(DEFAULTS).join(', ')})`);
		else if (!fits(value, DEFAULTS[key])) problems.push(`tune "${key}" is ${JSON.stringify(value)}, which is not like ${JSON.stringify(DEFAULTS[key])}, so it is left as it was`);
		else tune[key] = value;
	}
	return { tune, problems };
}

const WHEEL = 0.325; // m: the wheel every number above was chosen for
const HEIGHT = 1.37; // m: and the car
const PEAK = 1.2; // Tarmac's peak friction

/**
 * A car's numbers fitted to a model: the preset, with `overrides` on top, then made to suit the model's own wheels and
 * width. The same preset should pull, stop and top out alike on a small buggy and a big saloon, so anything that reaches
 * the road as torque over wheel radius goes with the radius. The centre of mass is kept low enough for the car to slide
 * before it tips: generated models are often tall and narrow.
 */
export function tuneFor(preset, overrides, { wheels, size }) {
	const given = overrides || {};
	const t = { ...DEFAULTS, ...(PRESETS[preset] || PRESETS.sport), ...given };
	const radius = wheels.reduce((sum, w) => sum + w.radius, 0) / wheels.length;
	const r = radius / WHEEL;
	for (const key of ['finalDrive', 'brakeTorque', 'handbrakeTorque', 'diffLimit']) t[key] *= r;
	for (const key of ['wheelInertia', 'limitedSlip']) t[key] *= r * r;
	if (given.travel === undefined) t.travel *= Math.min(1.8, Math.max(0.3, r));
	if (given.comHeight === undefined) {
		const halfTrack = Math.min(...wheels.map((w) => Math.abs(w.x)));
		t.comHeight = Math.min(t.comHeight * Math.max(0.3, size.height / HEIGHT), halfTrack / (1.3 * PEAK * Math.max(1, t.gripScale)));
	}
	return t;
}
