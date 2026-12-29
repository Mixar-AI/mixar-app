// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';

import * as THREE from 'three/webgpu';

import { Component } from '../../src/core/component.js';
import { LIMIT, land, near, struck } from '../physics/helpers.mjs';
import { BOX, lookAlong, run, walk } from './helpers.mjs';

const flat = (v) => Math.hypot(v.x, v.z);

test('stands still on the ground, feet touching it', LIMIT, async () => {
	const { game, entity, character } = await walk();
	assert.ok(near(entity.position.y, 0.9, 0.01), `at ${entity.position.y}`);
	const at = entity.position.clone();
	run(game, 3);
	assert.ok(entity.position.distanceTo(at) < 0.005, `drifted ${entity.position.distanceTo(at)}`);
	assert.deepEqual(character.snapshot(), { grounded: true, speed: 0, velocity: [0, 0, 0] });
	assert.deepEqual(game.physics.warnings, []);
	assert.deepEqual(game.errors, []);
});

test('put down with its feet underground, it stands on top', LIMIT, async () => {
	const { entity } = await walk({}, { at: [0, 0, 0] });
	assert.ok(near(entity.position.y, 0.9, 0.01), `at ${entity.position.y}`);
});

test('walks at `speed`, runs at `run_speed`, and stops', LIMIT, async () => {
	const { game, entity, character } = await walk({ speed: 3, run_speed: 8 });
	run(game, 1, { move_y: 1 });
	let from = entity.position.clone();
	run(game, 1, { move_y: 1 });
	assert.ok(near(flat(entity.position.clone().sub(from)), 3, 0.05), `walked ${flat(entity.position.clone().sub(from))} m in a second`);
	run(game, 1, { move_y: 1, run: 1 });
	from = entity.position.clone();
	run(game, 1, { move_y: 1, run: 1 });
	assert.ok(near(flat(entity.position.clone().sub(from)), 8, 0.1));
	assert.ok(near(character.snapshot().speed, 8, 0.1));
	run(game, 0.6);
	assert.ok(character.speed < 0.05);
	assert.ok(near(entity.position.y, 0.9, 0.01));
});

test('moves by the camera: forward is away from it, right is its right; without one, along the world\'s axes', LIMIT, async () => {
	const cases = [[[0, -0.3, -1], [0, -1], [1, 0]], [[1, 0, 0], [1, 0], [0, 1]], [[0, -1, 0], [0, -1], [1, 0]], [null, [0, 1], [1, 0]]];
	for (const [view, ahead, right] of cases) {
		for (const [controls, want] of [[{ move_y: 1 }, ahead], [{ move_x: 1 }, right]]) {
			const { game, entity } = await walk();
			if (view) lookAlong(game, view);
			run(game, 1, controls);
			assert.ok(near(entity.position.x / 3.7, want[0], 0.1) && near(entity.position.z / 3.7, want[1], 0.1), `${JSON.stringify(controls)} looking ${view}: ${entity.position.toArray()}`);
		}
	}
});

test('turns to face the way it goes, and stays upright', LIMIT, async () => {
	const { game, entity } = await walk();
	run(game, 1, { move_x: 1 });
	const nose = new THREE.Vector3(0, 0, 1).applyQuaternion(entity.quaternion);
	assert.ok(nose.x > 0.99, `faces ${nose.toArray()}`);
	assert.ok(new THREE.Vector3(0, 1, 0).applyQuaternion(entity.quaternion).y > 0.9999);
});

test('jumps to `jump_height`, once a press, and not from the air', LIMIT, async () => {
	for (const jump_height of [0.5, 1.2, 3]) {
		const { game, entity } = await walk({ jump_height });
		let highest = 0;
		let takeoffs = 0;
		let up = false;
		run(game, 2.5, (t) => ({ jump: t < 0.4 || (t > 0.5 && t < 0.52) ? 1 : 0 }), () => {
			highest = Math.max(highest, entity.position.y - 0.9);
			const rising = entity.position.y > 0.93;
			if (rising && !up) takeoffs += 1;
			up = rising;
		});
		assert.ok(near(highest, jump_height, 0.04), `${highest} for ${jump_height}`);
		assert.equal(takeoffs, 1);
		assert.ok(near(entity.position.y, 0.9, 0.01));
	}
});

test('a press just before landing still jumps, and so does one just after an edge', LIMIT, async () => {
	const early = await walk({ jump_height: 1.2 }, { at: [0, 2.9, 0], settle: 0 });
	let pressed = false;
	let lowest = 9;
	run(early.game, 1.2, () => {
		const now = !pressed && early.entity.position.y < 1.3;
		pressed ||= now;
		return { jump: now ? 1 : 0 };
	}, () => (lowest = Math.min(lowest, early.entity.position.y)) > 0);
	assert.ok(early.entity.position.y > 1.3 && lowest < 0.95, `at ${early.entity.position.y}`);

	const late = await walk({}, { more: [BOX('Deck', [4, 2, 4], [0, 1, 0])], at: [0, 2.9, 0] });
	let off = 0;
	let highest = 0;
	run(late.game, 1.2, () => ({ move_y: 1, jump: off === 6 ? 1 : 0 }), () => {
		if (!late.character.grounded) off += 1;
		highest = Math.max(highest, late.entity.position.y);
	});
	assert.ok(highest > 3.7, `reached ${highest}`);
});

test('does not go through or up a wall, even running at it, and slides along it', LIMIT, async () => {
	const { game, entity, character } = await walk({}, { more: [BOX('Wall', [40, 4, 1], [0, 2, 5])] });
	run(game, 3, { move_y: 1, run: 1 });
	assert.ok(entity.position.z < 4.5 - 0.35 + 0.01 && entity.position.z > 4, `at z ${entity.position.z}`);
	assert.ok(near(entity.position.y, 0.9, 0.02), `at y ${entity.position.y}`);
	assert.ok(character.speed < 0.5);
	run(game, 1, { move_y: 0.7, move_x: 0.7 });
	assert.ok(entity.position.x > 1.8 && near(entity.position.y, 0.9, 0.02), `slid to ${entity.position.toArray()}`);
});

test('climbs steps up to `step_height`, stairs too, and stops at a higher one', LIMIT, async () => {
	for (const speed of [1.5, 4]) {
		for (const [height, step_height, climbs] of [[0.2, 0.35, true], [0.33, 0.35, true], [0.45, 0.35, false], [0.5, 0.35, false], [0.18, 0.2, true], [0.32, 0.2, false], [0.55, 0.6, true], [0.72, 0.6, false]]) {
			const { game, entity } = await walk({ step_height, speed }, { more: [BOX('Step', [10, height, 10], [0, height / 2, 7])] });
			run(game, 5 / speed, { move_y: 1 });
			const rose = entity.position.y - 0.9;
			assert.ok(near(rose, climbs ? height : 0, 0.05), `a ${height} m step with step_height ${step_height} at ${speed} m/s: rose ${rose}`);
		}
	}
	const stairs = Array.from({ length: 12 }, (_, i) => BOX(`Stair${i}`, [4, 0.18 * (i + 1), 0.3], [0, 0.09 * (i + 1), 2 + i * 0.3]));
	const { game, entity, character } = await walk({}, { more: [...stairs, BOX('Landing', [4, 0.18 * 12, 6], [0, 0.09 * 12, 8.45])] });
	run(game, 2.2, { move_y: 1 });
	assert.ok(near(entity.position.y, 0.9 + 0.18 * 12, 0.03), `at ${entity.position.toArray()}`);
	let airborne = 0;
	run(game, 2.2, { move_y: -1 }, () => (character.grounded ? 0 : (airborne += 1)));
	assert.ok(near(entity.position.y, 0.9, 0.03), `came down to ${entity.position.toArray()}`);
	assert.ok(airborne < 30, `${airborne} steps in the air coming down`);
});

test('walks up a slope under `slope_limit`, stands on it, sticks to it going down, and slides off a steeper one', LIMIT, async () => {
	const slope = (degrees) => land(60, 30, (_x, z) => Math.max(0, z) * Math.tan((degrees * Math.PI) / 180));
	for (const flipped of [false, true]) {
		const hill = flipped ? land(60, 30, (_x, z) => Math.max(0, z) * Math.tan(Math.PI / 6), true) : slope(30);
		const ground = { id: 'Land', node: 'Land', components: { body: {} } };
		const { game, entity, character } = await walk({}, { ground, nodes: new Map([['Land', hill]]) });
		run(game, 2, { move_y: 1 });
		assert.ok(entity.position.y > 3, `climbed to ${entity.position.y}`);
		run(game, 0.5);
		const at = entity.position.clone();
		run(game, 2);
		assert.ok(entity.position.distanceTo(at) < 0.03, `slid ${entity.position.distanceTo(at)}`);
		let airborne = 0;
		run(game, 1, { move_y: -1, run: 1 }, () => (character.grounded ? 0 : (airborne += 1)));
		assert.ok(airborne < 6, `${airborne} steps in the air going down`);
	}
	const { game, entity } = await walk({}, { ground: { id: 'Land', node: 'Land', components: { body: {} } }, nodes: new Map([['Land', slope(65)]]) });
	run(game, 4, { move_y: 1 });
	assert.ok(entity.position.y < 1.8, `climbed 65 degrees to ${entity.position.y}`);
});

test('its feet stay exactly on the ground, however big that is and whatever it is made of', LIMIT, async () => {
	const mesh = (cells) => ({ ground: { id: 'Land', node: 'Land', components: { body: {} } }, nodes: new Map([['Land', land(2000, cells)]]) });
	for (const [name, options] of Object.entries({ 'a 2 km plane': {}, 'two 2 km triangles': mesh(1), '20 m triangles': mesh(100) })) {
		const { game, entity, character } = await walk({}, options);
		let off = 0;
		let airborne = 0;
		run(game, 2, { move_y: 0.8, move_x: 0.35, run: 1 }, () => {
			off = Math.max(off, Math.abs(entity.position.y - 0.9));
			if (!character.grounded) airborne += 1;
		});
		assert.ok(off < 1e-3 && airborne === 0, `${name}: ${off} m off the ground, ${airborne} steps in the air`);
		// A quarter of a second is lost to picking up speed.
		assert.ok(near(flat(entity.position), 7 * Math.hypot(0.8, 0.35) * 1.93, 0.15), `${name}: went ${flat(entity.position)} m`);
	}
});

test('falls 300 m onto two big triangles and stops on them', LIMIT, async () => {
	const { game, entity, character } = await walk({}, { ground: { id: 'Land', node: 'Land', components: { body: {} } }, nodes: new Map([['Land', land(2000, 1)]]), at: [3, 300, 3], settle: 0 });
	let lowest = 300;
	run(game, 12, {}, () => (lowest = Math.min(lowest, entity.position.y)) > -9);
	assert.ok(near(lowest, 0.9, 1e-3) && character.grounded, `got to ${lowest}`);
});

test('walks off a kerb smoothly, and can stand with half a foot over a drop', LIMIT, async () => {
	const kerb = await walk({}, { more: [BOX('Kerb', [10, 0.3, 4], [0, 0.15, 0])], at: [0, 1.2, 0] });
	let last = kerb.entity.position.clone();
	run(kerb.game, 1.2, { move_y: 1 }, () => {
		const { y, z } = kerb.entity.position;
		assert.ok(y <= last.y + 1e-4 && last.y - y < 0.12, `from ${last.y} to ${y} in a step`);
		assert.ok(z - last.z < 0.04, `${z - last.z} m along in a step`);
		assert.ok(kerb.character.grounded);
		last = kerb.entity.position.clone();
	});
	assert.ok(near(last.y, 0.9, 1e-3) && last.z > 4, `ended at ${last.toArray()}`);

	const { game, entity, character } = await walk({}, { more: [BOX('Deck', [4, 2, 4], [0, 1, 0])], at: [0, 2.9, 2.1] });
	const at = entity.position.clone();
	run(game, 1);
	assert.ok(character.grounded && entity.position.distanceTo(at) < 0.01 && near(at.y, 2.9, 0.03), `at ${entity.position.toArray()}`);
	run(game, 1.5, { move_y: 1 });
	assert.ok(near(entity.position.y, 0.9, 1e-3) && character.grounded, 'and walks off it');
});

test('does not squeeze in under a roof that is too low, on the ground or up a step', LIMIT, async () => {
	for (const speed of [0.5, 4]) {
		const { game, entity } = await walk({ speed }, { more: [BOX('Roof', [10, 0.5, 10], [0, 1.95, 7])] });
		run(game, 4 / speed, { move_y: 1 });
		assert.ok(entity.position.z < 2 && near(entity.position.y, 0.9, 0.01), `1.7 m high, at ${speed} m/s: got to ${entity.position.toArray()}`);
	}
	const { game, entity } = await walk({}, { more: [BOX('Step', [10, 0.3, 10], [0, 0.15, 7]), BOX('Roof', [10, 0.5, 10], [0, 2.2, 7.2])] });
	run(game, 2, { move_y: 1 });
	assert.ok(entity.position.z < 2.1, `1.65 m over a step: got to ${entity.position.toArray()}`);
});

test('its head stops at a ceiling and it falls straight back', LIMIT, async () => {
	const { game, entity } = await walk({ jump_height: 3 }, { more: [BOX('Roof', [6, 0.5, 6], [0, 2.65, 0])] });
	let highest = 0;
	run(game, 0.1, { jump: 1 });
	run(game, 0.6, {}, () => (highest = Math.max(highest, entity.position.y)) > 0);
	assert.ok(highest < 1.55 && highest > 1.4, `rose to ${highest}`);
	assert.ok(near(entity.position.y, 0.9, 0.02), 'and is down again');
});

test('pushes a crate, but not a wall of a thing', LIMIT, async () => {
	const crate = (id, mass, x) => BOX(id, [0.8, 0.8, 0.8], [x, 0.4, 2], { components: { body: { type: 'dynamic', mass } } });
	const { game, entity } = await walk({}, { more: [crate('Light', 15, 0), crate('Heavy', 20000, 6)] });
	const bumps = [];
	entity.on('collision', (event) => bumps.push(event));
	run(game, 2, { move_y: 1 });
	assert.ok(game.find('Light').position.z > 3, `pushed to ${game.find('Light').position.z}`);
	assert.deepEqual(bumps.map(({ other }) => other.id), ['Light'], 'one bump for one push');
	assert.ok(near(bumps[0].impulse, (4 * 70 * 15) / 85, 8) && bumps[0].normal.z < -0.99, `${bumps[0].impulse} N s`);
	game.physics.teleport(entity, [6, 0.9, 0]);
	run(game, 2, { move_y: 1 });
	assert.ok(game.find('Heavy').position.z < 2.1, `pushed to ${game.find('Heavy').position.z}`);
});

/** Moves its entity in fixed steps, as the `mover` component does. */
class Shuttle extends Component {
	static type = 'shuttle';
	static defaults = { velocity: [0, 0, 0], spin: 0 };
	fixedUpdate(dt) {
		this.entity.position.addScaledVector(new THREE.Vector3(...this.props.velocity), dt);
		this.entity.object3d.rotateY(this.props.spin * dt);
	}
}

test('goes along with a platform: across, up, down and round', LIMIT, async () => {
	const ride = async (shuttle, at = [0, 1.9, 0]) => {
		const deck = BOX('Deck', [6, 1, 6], [0, 0.5, 0], { components: { body: { type: 'kinematic' }, shuttle } });
		const { game, entity, character } = await walk({}, { more: [deck], at, settle: 0, start: false, prepare: (g) => g.registry.registerComponent(Shuttle) });
		game.start();
		game.step(1);
		return { game, entity, character, deck: game.find('Deck') };
	};
	const across = await ride({ velocity: [2, 0, 0] });
	run(across.game, 3);
	assert.ok(near(across.entity.position.x, across.deck.position.x, 0.1), `${across.entity.position.x} on a deck at ${across.deck.position.x}`);
	assert.equal(across.character.snapshot().speed, 0);

	const up = await ride({ velocity: [0, 1.5, 0] });
	run(up.game, 2);
	assert.ok(near(up.entity.position.y - up.deck.position.y, 1.4, 0.04), `${up.entity.position.y - up.deck.position.y} above its middle`);

	const down = await ride({ velocity: [0, -0.4, 0] });
	run(down.game, 1);
	assert.ok(near(down.entity.position.y - down.deck.position.y, 1.4, 0.04) && down.character.grounded, `${down.entity.position.y - down.deck.position.y}`);

	const round = await ride({ spin: 1 }, [2, 1.9, 0]);
	run(round.game, 1.5);
	assert.ok(near(Math.hypot(round.entity.position.x, round.entity.position.z), 2, 0.05));
	assert.ok(near(Math.atan2(-round.entity.position.z, round.entity.position.x), 1.5, 0.05), `${round.entity.position.toArray()}`);
	assert.ok(near(round.character.heading, 1.5, 0.05), `heading ${round.character.heading}`);
});

test('sets off sensors, and hears of bumping into something that is moved by hand', LIMIT, async () => {
	const coin = { id: 'Coin', primitive: { shape: 'sphere', size: [0.4, 0.4, 0.4] }, transform: { position: [0, 0.8, 2] }, components: { body: { sensor: true } } };
	const door = BOX('Door', [2, 2, 0.2], [0, 1, 6], { components: { body: { type: 'kinematic' } } });
	const { game, entity } = await walk({}, { more: [coin, door] });
	const heard = [];
	game.find('Coin').on('trigger_enter', (event) => heard.push(`in ${event.other.id}`));
	game.find('Coin').on('trigger_exit', (event) => heard.push(`out ${event.other.id}`));
	const bumps = [];
	entity.on('collision', (event) => bumps.push(event));
	run(game, 3, { move_y: 1 });
	assert.deepEqual(heard, ['in Hero', 'out Hero']);
	assert.equal(bumps.length, 1, 'one bump, though it leans on it');
	assert.equal(bumps[0].other.id, 'Door');
	assert.ok(bumps[0].normal.z < -0.9 && bumps[0].impulse > 100, `${bumps[0].impulse}`);
});

test('teleport, setVelocity, a moved object and `active` all work on it', LIMIT, async () => {
	const { game, entity, character } = await walk();
	run(game, 0.5, { move_y: 1 });
	game.physics.teleport(entity, [10, 0, 10], new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), Math.PI / 2));
	assert.ok(near(entity.position.y, 0.9, 0.02) && character.speed === 0, `put at ${entity.position.toArray()}`);
	assert.ok(near(character.heading, Math.PI / 2, 0.01));
	run(game, 0.2);
	game.physics.setVelocity(entity, [0, 8, 0]);
	let highest = 0;
	run(game, 1.8, {}, () => (highest = Math.max(highest, entity.position.y)) > 0);
	assert.ok(near(highest - 0.9, 64 / 19.62, 0.1), `thrown ${highest - 0.9} m up`);
	entity.position.x = 20;
	run(game, 0.2);
	assert.ok(near(entity.position.x, 20, 0.01));
	entity.setActive(false);
	assert.equal(struck(game.physics.raycast([20, 1, 5], [0, 0, 1], 10)), null, 'rays pass through it at once');
	entity.setActive(true);
	run(game, 0.5, { move_y: 1 });
	assert.ok(entity.position.z > 11);
	game.destroy(entity);
	run(game, 0.2);
	assert.deepEqual(game.errors, []);
});

test('scripts walk it with setInput, along the world\'s axes whatever the camera does', LIMIT, async () => {
	const { game, entity, character } = await walk({ controls: 'none' });
	lookAlong(game, [0.7, 0, -0.7]);
	run(game, 0.5, { move_y: 1 });
	assert.ok(flat(entity.position) < 0.01, 'not the player\'s');
	character.setInput({ move_x: 1, move_y: 1 });
	run(game, 1);
	assert.ok(near(entity.position.x, entity.position.z, 0.05) && near(flat(entity.position), 3.7, 0.2), `went to ${entity.position.toArray()}`);
	character.setInput({ jump: true });
	run(game, 0.3);
	assert.ok(entity.position.y > 1.5);
	character.setInput(null);
	run(game, 2);
	assert.ok(character.speed < 0.05 && character.grounded);
});
