// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Not a test: how each preset drives, in numbers. `node test/vehicle/_bench.mjs [preset ...]`. The guide's table comes from
// here; run it again after changing tune.js, tyres.js or car.js.

import { GROUND } from '../physics/helpers.mjs';
import { PRESETS } from '../../src/vehicle/tune.js';
import { drive, kmh, model, run } from './helpers.mjs';

const FAR = { ...GROUND, primitive: { ...GROUND.primitive, size: [40000, 40000] } }; // Top speed takes a few kilometres
const SHAPES = {
	truck: { width: 2.5, height: 3, length: 7.5, radius: 0.5 },
	kart: { width: 1.3, height: 0.7, length: 1.9, radius: 0.14 },
};
const degrees = (radians) => Math.abs((radians * 180) / Math.PI);
const drift = ({ car }) => degrees(Math.atan2(car.sideSpeed, Math.abs(car.forwardSpeed)));

/** A fresh car of this preset on tarmac, brought up to `from` km/h. */
async function car(preset, from = 0) {
	const set = await drive({ preset }, { car: model(SHAPES[preset]), ground: FAR });
	if (from) run(set.game, 40, { throttle: 1 }, () => kmh(set.vehicle) < from);
	return set;
}

const asked = process.argv.slice(2);
for (const preset of asked.length ? asked : Object.keys(PRESETS)) {
	const row = { preset };

	let set = await car(preset);
	const seconds = run(set.game, 40, { throttle: 1 }, () => kmh(set.vehicle) < 100);
	row['0-100 s'] = kmh(set.vehicle) >= 99.9 ? seconds.toFixed(2) : 'never';
	run(set.game, 60, { throttle: 1 });
	row['top km/h'] = Math.round(kmh(set.vehicle));

	set = await car(preset, 80);
	const from = set.entity.position.clone();
	run(set.game, 20, { brake: 1 }, () => set.car.forwardSpeed > 0.3);
	row['80-0 m'] = set.entity.position.distanceTo(from).toFixed(1);

	// Full lock, held at 60: how hard it corners, how far it leans.
	set = await car(preset, 60);
	let lean = 0;
	const pull = [];
	run(set.game, 5, () => ({ throttle: kmh(set.vehicle) < 60 ? 1 : 0, steer: 1 }), (t) => {
		lean = Math.max(lean, degrees(Math.asin(set.car.side.y)));
		if (t > 2) pull.push(Math.abs(set.car.yawRate * set.vehicle.speed) / 9.81);
	});
	row['corner g'] = (pull.reduce((sum, g) => sum + g, 0) / pull.length).toFixed(2);
	row['lean deg'] = lean.toFixed(1);

	// Flat out on a keyboard, left and right every 0.8 s: does it stay up, and does it spin?
	set = await car(preset, 80);
	let upright = 1;
	let wide = 0;
	run(set.game, 10, (t) => ({ throttle: 1, steer: Math.floor(t / 0.8) % 2 ? 1 : -1 }), () => {
		upright = Math.min(upright, set.car.up.y);
		wide = Math.max(wide, drift(set));
	});
	row['slalom up'] = upright.toFixed(3);
	row['slalom drift'] = Math.round(wide);

	set = await car(preset, 60);
	wide = 0;
	run(set.game, 1, { steer: 1, handbrake: 1 }, () => {
		wide = Math.max(wide, drift(set));
	});
	row['handbrake drift'] = Math.round(wide);

	set = await car(preset);
	run(set.game, 6, { brake: 1 });
	row['reverse km/h'] = Math.round(-set.car.forwardSpeed * 3.6);

	if (set.game.errors.length || set.game.physics.warnings.length) row.problems = [...set.game.errors.map((e) => e.message), ...set.game.physics.warnings].join('; ');
	console.log(JSON.stringify(row));
}
