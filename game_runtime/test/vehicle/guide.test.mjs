// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The numbers the guide topic `vehicle` gives, measured on the engine's car.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

import { Vehicle } from '../../src/vehicle/component.js';
import { wheelName } from '../../src/vehicle/names.js';
import { SURFACES } from '../../src/vehicle/surfaces.js';
import { DEFAULTS, PRESETS } from '../../src/vehicle/tune.js';
import { GROUND, LIMIT, near } from '../physics/helpers.mjs';
import { drive, kmh, model, run } from './helpers.mjs';

const guide = await readFile(new URL('../../../src/scripts/mixar/modules/game_engine/core/guide/vehicle.md', import.meta.url), 'utf8');
const cells = (start) => guide.split('\n').find((line) => line.startsWith(`| \`${start}\` |`))?.split('|').slice(2, -1).map((cell) => cell.trim());
const FAR = { ...GROUND, primitive: { ...GROUND.primitive, size: [40000, 40000] } };
const SHAPES = { truck: { width: 2.5, height: 3, length: 7.5, radius: 0.5 }, kart: { width: 1.3, height: 0.7, length: 1.9, radius: 0.14 } };
const car = (preset, options = {}) => drive({ preset, ...options.props }, { car: model(SHAPES[preset]), ground: FAR, ...options });

/** Seconds to `speed` km/h, then metres to stop from there. */
function sprint({ game, vehicle }, speed) {
	return run(game, 40, { throttle: 1 }, () => kmh(vehicle) < speed);
}
function stop({ game, entity, car: { forwardSpeed }, vehicle }) {
	assert.ok(forwardSpeed > 0);
	const from = entity.position.clone();
	run(game, 30, { brake: 1 }, () => vehicle.forwardSpeed > 0.3);
	return entity.position.distanceTo(from);
}

test('the props table is the component\'s defaults', () => {
	const table = guide.slice(guide.indexOf('## Props and defaults'), guide.indexOf('## Presets'));
	const shown = Object.fromEntries([...table.matchAll(/^\| `(\w+)` \| `(.+?)` \|/gm)].map(([, name, value]) => [name, JSON.parse(value)]));
	assert.deepEqual(shown, Vehicle.defaults);
});

test('the presets table is what they do', LIMIT, async () => {
	for (const preset of Object.keys(PRESETS)) {
		const [hundred, top, braking] = cells(preset).map(parseFloat);
		const set = await car(preset);
		assert.ok(near(sprint(set, 100), hundred, 0.06), `${preset}: 100 km/h`);
		run(set.game, 60, { throttle: 1 });
		assert.ok(near(kmh(set.vehicle), top, 1), `${preset}: ${kmh(set.vehicle)} km/h`);
		const second = await car(preset);
		sprint(second, 80);
		const metres = stop(second);
		assert.ok(near(metres, braking, 0.6), `${preset}: ${metres} m`);
	}
});

test('the tune table names real numbers, with the sport\'s values, and the ones measured hold', LIMIT, async () => {
	const table = guide.slice(guide.indexOf('## `tune`'), guide.indexOf('## Surfaces'));
	const rows = [...table.matchAll(/^\| `(\w+)` \| (\S+) \|/gm)];
	assert.ok(rows.length >= 14);
	for (const [, key, value] of rows) assert.equal(JSON.parse(value), { ...DEFAULTS, ...PRESETS.sport }[key], key);
	for (const [, key] of table.slice(table.indexOf('Also `hertz`')).matchAll(/`(\w+)`/g)) assert.ok(key in DEFAULTS, key);
	const tuned = (tune) => car('sport', { props: { tune } });
	assert.ok(near(sprint(await tuned({ torque: 215 }), 100), 7.6, 0.06));
	assert.ok(near(sprint(await tuned({ mass: 2600 }), 100), 7, 0.06));
	for (const [finalDrive, top] of [[3, 278], [5.5, 164]]) {
		const set = await tuned({ finalDrive });
		run(set.game, 60, { throttle: 1 });
		assert.ok(near(kmh(set.vehicle), top, 1.5), `${finalDrive}: ${kmh(set.vehicle)}`);
	}
	const weak = await tuned({ brakeTorque: 2400 });
	sprint(weak, 80);
	assert.ok(near(stop(weak), 39, 0.6));
	const tall = await tuned({ comHeight: 0.9 });
	sprint(tall, 80);
	let up = 1;
	run(tall.game, 10, (t) => ({ throttle: 1, steer: Math.floor(t / 0.8) % 2 ? 1 : -1 }), () => (up = Math.min(up, tall.car.up.y)) > 0);
	assert.ok(up <= 0, 'a high centre of mass rolls it over');
});

test('the surfaces table is what they do', LIMIT, async () => {
	for (const surface of Object.keys(SURFACES)) {
		const [seconds, metres] = cells(surface).map(parseFloat);
		const set = await car('sport', { ground: { ...FAR, components: { body: { surface } } } });
		assert.ok(near(sprint(set, 80), seconds, 0.06), surface);
		const far = stop(set);
		assert.ok(near(far, metres, 0.6), `${surface}: ${far} m`);
	}
});

test('the wheel names it calls good are, and the others aren\'t', () => {
	const row = (start) => [...guide.split('\n').find((line) => line.startsWith(`| ${start} |`)).matchAll(/`([^`]+)`/g)].map(([, name]) => name);
	for (const word of row('Wheel word').filter((name) => !name.includes('_'))) assert.equal(wheelName(`${word}_fl`)?.corner, 'fl', word);
	for (const name of row('Good')) assert.ok(wheelName(name)?.corner, name);
	for (const word of row('Not a wheel')) assert.equal(wheelName(`wheel_${word}_fl`), null, word);
	for (const [name, wheel] of [['wheel_1', true], ['axle_2_wheel_l', true], ['wheel_axle_f', false], ['wheel_cover_fl', false]]) {
		assert.ok(guide.includes(`\`${name}\``), name);
		assert.equal(!!wheelName(name), wheel, name);
	}
});

test('its wheel_data drives a one-piece car', LIMIT, async () => {
	const [, text] = guide.match(/"wheel_data": (\[[\s\S]*?\])\n```/);
	const { game, vehicle } = await drive({ wheel_data: JSON.parse(text) }, { car: model({ wheels: false }) });
	run(game, 2, { throttle: 1 });
	assert.ok(kmh(vehicle) > 55 && game.physics.warnings.length === 0);
});
