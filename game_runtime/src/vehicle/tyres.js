// SPDX-FileCopyrightText: 2026 Patch
// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The engine, differentials, brakes and tyres of a Car (car.js). Ported from src/car.js of Patch's "Realistic car" block
// (https://git.patch.gg/patch/car.git @ 96d732c, MIT); what that ported in turn is listed in car.js.

import { RPM, clamp } from './maths.js';
import { SURFACES, slipCurve } from './surfaces.js';

const SMALL_STEPS = 14;

/**
 * The engine, differentials and tyres together, in small steps so a wheel can lock or spin up without blowing up. The
 * body's speed is held still through them; the forces they add up to go to the body once, at the contact points.
 */
export function solveTyres(car, dt) {
	const t = car.tune;
	const { throttle, brake } = readPedals(car);
	readSlip(car, dt);

	// Engine: what it can give at its current revs. Pulling away, the clutch slips at launch revs.
	const ratio = car.ratio();
	const inGear = car.shifting <= 0;
	const driven = car.wheels.filter((w) => (w.front ? t.frontDrive > 0 : t.frontDrive < 1));
	const wheelSpin = driven.reduce((sum, w) => sum + w.spin, 0) / driven.length;
	const rpmFromWheels = Math.abs(wheelSpin * ratio) * RPM;
	const launchRpm = t.idle + (t.launch - t.idle) * throttle;
	let rpm = Math.max(rpmFromWheels, launchRpm);
	if (!inGear) rpm = Math.max(t.idle, car.rpm + (rpmFromWheels - car.rpm) * Math.min(1, dt * 14));
	const overRev = rpm > t.redline * 1.02;
	car.rpm += (Math.min(rpm, t.redline * 1.03) - car.rpm) * Math.min(1, dt * 18);
	car.rpm = Math.max(t.idle, car.rpm);

	// Traction control: eases the throttle as the driven tyres pass their peak.
	if (t.assists) {
		let worst = 0;
		// Combined slip: it also eases off when the car's sliding sideways, which is most of keeping it from spinning.
		// The front tyres' slip angle is the driver's business: only their wheelspin counts.
		for (const w of driven) if (w.inContact) worst = Math.max(worst, w.front ? Math.abs(w.slipRatio) / SURFACES[w.surface].kappa : w.slip);
		const over = clamp((worst - 1.25) / 1.4, 0, 1);
		car.tractionCut += (over - car.tractionCut) * Math.min(1, dt * (over > car.tractionCut ? 30 : 7));
	} else car.tractionCut = 0;
	const applied = throttle * (1 - car.tractionCut * 0.92);
	car.throttleOut = applied;
	const engineTorque = overRev ? 0 : car.torqueAt(car.rpm) * applied;
	// Shut throttle: the engine holds it back, through the gears, when the wheels are turning the way the gear goes.
	const signRatio = Math.sign(ratio);
	const withGear = wheelSpin * signRatio > 0;
	const engineDrag = inGear && withGear && rpmFromWheels > t.idle * 1.1 ? t.engineBrake * car.rpm * (1 - applied) : 0;
	let driveTotal = inGear ? (engineTorque - engineDrag) * Math.abs(ratio) * t.efficiency * signRatio : 0;
	// With the handbrake on, the rear is unclutched from the engine, as on a rally car.
	const handbrake = car.input.handbrake > 0;
	if (handbrake && t.frontDrive === 0) driveTotal = 0;
	const frontShare = handbrake ? (t.frontDrive > 0 ? 1 : 0) : t.frontDrive;
	const engineInertia = inGear ? (t.engineInertia * ratio * ratio) / Math.max(1, car.driveWheelCount) : 0;

	// Small steps of wheel speed and tyre force. Force is averaged over them for the body.
	const h = dt / SMALL_STEPS;
	for (const w of car.wheels) {
		w.avgX = 0;
		w.avgY = 0;
	}
	for (let i = 0; i < SMALL_STEPS; i++) {
		for (const axle of [car.driven.front, car.driven.rear]) {
			const share = axle === car.driven.front ? frontShare : 1 - frontShare;
			const axleTorque = driveTotal * share;
			// A limited-slip differential: a torque that drags the faster wheel back and the slower up.
			const [a, b] = axle;
			const lock = share > 0 ? clamp((a.spin - b.spin) * t.limitedSlip, -t.diffLimit, t.diffLimit) : 0;
			for (const w of axle) {
				const diff = w === a ? -lock : lock;
				stepWheel(car, w, axleTorque / 2 + diff * 0.5, brake, handbrake && !w.front, share > 0 ? engineInertia : 0, h);
			}
		}
	}
	pushBody(car, dt);
}

/** Which pedal means what: S brakes while it's rolling forward, and asks for reverse once it's stopped. */
function readPedals(car) {
	const t = car.tune;
	const { input } = car;
	const movingBack = car.forwardSpeed < -0.5;
	car.forwardRequest = input.throttle > 0;
	car.reverseRequest = input.brake > 0 && !(input.throttle > 0);
	let throttle = car.gear > 0 ? input.throttle : input.brake;
	let brake = car.gear > 0 ? input.brake : input.throttle;
	if (movingBack && car.gear > 0 && input.throttle > 0) brake = Math.max(brake, input.throttle);
	if (car.shifting > 0) throttle = 0;
	if (!input.throttle && !input.brake) {
		// With nothing pressed at a crawl, it holds still rather than rolling away.
		if (Math.abs(car.forwardSpeed) < 0.6) brake = Math.max(brake, 0.25);
		// And it dies away rather than rolling on and on: at low revs, where the engine's stopped holding it back, and rolling
		// backwards in a forward gear after a spin.
		if (Math.abs(car.forwardSpeed) < t.coastSpeed || car.forwardSpeed * car.gear < -0.5) brake = Math.max(brake, t.coastBrake);
	}
	if (input.handbrake > 0) brake = Math.max(brake, t.handbrakeDrag);
	return { throttle, brake };
}

/** The ground velocity at each tyre, and its slip angle, once per step. */
function readSlip(car, dt) {
	const v = car.body.linvel();
	const w0 = car.body.angvel();
	const { com, forward, side } = car;
	for (const w of car.wheels) {
		w.fx = 0;
		w.fy = 0;
		w.vx = 0;
		w.vz = 0;
		if (!w.inContact || w.load <= 0) continue;
		const rx = w.contact.x - com.x;
		const ry = w.contact.y - com.y;
		const rz = w.contact.z - com.z;
		const px = v.x + (w0.y * rz - w0.z * ry);
		const py = v.y + (w0.z * rx - w0.x * rz);
		const pz = v.z + (w0.x * ry - w0.y * rx);
		// The tyre's own axes, flat on the ground under it.
		const s = Math.sin(w.steerAngle);
		const c = Math.cos(w.steerAngle);
		let fx = forward.x * c + side.x * s;
		let fy = forward.y * c + side.y * s;
		let fz = forward.z * c + side.z * s;
		const n = w.normal;
		const d = fx * n.x + fy * n.y + fz * n.z;
		fx -= n.x * d;
		fy -= n.y * d;
		fz -= n.z * d;
		const len = Math.hypot(fx, fy, fz) || 1;
		fx /= len;
		fy /= len;
		fz /= len;
		// Left of the tyre: up × forward.
		const lx = n.y * fz - n.z * fy;
		const ly = n.z * fx - n.x * fz;
		const lz = n.x * fy - n.y * fx;
		w.axisF = { x: fx, y: fy, z: fz };
		w.axisL = { x: lx, y: ly, z: lz };
		w.vz = px * fx + py * fy + pz * fz;
		w.vx = px * lx + py * ly + pz * lz;
		// The slip angle takes a little rolling to build: tyre relaxation. It also keeps this steady at a crawl.
		const rolling = Math.abs(w.vz) + Math.abs(w.vx) * 0.25;
		const wanted = Math.atan2(w.vx, Math.max(Math.abs(w.vz), 1.2));
		const blend = 1 - Math.exp((-(rolling + 2) * dt) / car.tune.relaxation);
		w.slipAngle += (wanted - w.slipAngle) * blend;
	}
}

function stepWheel(car, w, drive, brakePedal, handbrake, engineInertia, h) {
	const t = car.tune;
	const inertia = w.inertia + engineInertia;
	const surface = SURFACES[w.surface];
	let force = 0;
	let lateral = 0;
	if (w.inContact && w.load > 0) {
		const groundSpeed = w.vz;
		const wheelSpeed = w.spin * w.radius;
		const denom = Math.max(Math.abs(groundSpeed), Math.abs(wheelSpeed) * 0.5, 4.5);
		const kappa = clamp((wheelSpeed - groundSpeed) / denom, -1.2, 1.2);
		w.slipRatio = kappa;
		// Combined slip: how far along the curve the tyre is, whichever way it's slipping.
		const sx = kappa / surface.kappa;
		const sy = Math.tan(w.slipAngle) / Math.tan(surface.alpha);
		const rho = Math.hypot(sx, sy);
		w.slip = rho;
		const nominal = w.sprung * car.gravity;
		const mu = surface.mu * t.gripScale * (1 - t.loadSensitivity * (w.load / nominal - 1));
		const peak = Math.max(0.2 * surface.mu, mu) * w.load;
		const total = peak * slipCurve(rho, surface.falloff);
		if (rho > 1e-5) {
			force = (total * sx) / rho;
			// Past its peak, sideways, it ploughs.
			lateral = (-total * sy * (1 + surface.scrub * clamp((Math.abs(sy) - 1) / 2, 0, 1))) / rho;
		}
	} else {
		w.slip = 0;
		w.slipRatio = 0;
	}

	// Brakes, with ABS easing the pedal as a tyre passes its peak.
	let brakeTorque = brakePedal * w.brakeMax;
	if (t.assists && brakePedal > 0 && w.inContact && !handbrake) {
		const over = (Math.abs(w.slipRatio) - surface.kappa) / surface.kappa;
		if (w.slipRatio < 0 && over > 0) brakeTorque *= Math.max(0.15, 1 - over * 1.6);
	}
	if (handbrake) brakeTorque += t.handbrakeTorque / 2;

	const net = drive - force * w.radius;
	let spin = w.spin + (net / inertia) * h;
	const stop = (brakeTorque / inertia) * h;
	// Brakes can stop a wheel, not turn it back.
	if (Math.abs(spin) <= stop) spin = 0;
	else spin -= Math.sign(spin) * stop;
	w.spin = spin;
	if (!w.inContact) w.spin *= 1 - 0.3 * h;
	w.avgY += force;
	w.avgX += lateral;
}

/** All that, on the body, at each tyre's contact. */
function pushBody(car, dt) {
	for (const w of car.wheels) {
		if (!w.inContact || w.load <= 0) continue;
		w.fx = w.avgX / SMALL_STEPS;
		w.fy = w.avgY / SMALL_STEPS;
		// A tyre can only take out the sideways speed it's got, not put it back the other way.
		const stop = (w.sprung * Math.abs(w.vx)) / dt;
		if (Math.abs(w.fx) > stop) w.fx = Math.sign(w.fx) * stop;
		const rolling = SURFACES[w.surface].rolling * w.load * Math.tanh(w.vz);
		const ff = w.fy - rolling;
		const { axisL, axisF } = w;
		car.body.applyImpulseAtPoint({ x: (axisL.x * w.fx + axisF.x * ff) * dt, y: (axisL.y * w.fx + axisF.y * ff) * dt, z: (axisL.z * w.fx + axisF.z * ff) * dt }, w.contact, true);
	}
}
