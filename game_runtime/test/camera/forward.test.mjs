// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// "Forward" for whoever steers by the view: `game.camera.yaw`, and a real character walking by it. The real camera system runs
// here: it needs no canvas, only a game that isn't headless.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { install as installCamera } from '../../src/camera/index.js';
import { wrapAngle } from '../../src/camera/math.js';
import { install as installCharacter } from '../../src/character/index.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { install as installInput } from '../../src/input/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { install as installRules } from '../../src/rules/index.js';
import { GROUND, LIMIT } from '../physics/helpers.mjs';

const FRAME = 1 / 60;
const EAST = Math.PI / 2; // +X
const facing = (yaw) => [0, Math.sin(yaw / 2), 0, Math.cos(yaw / 2)];
const HERO = { id: 'Hero', tags: ['player'], primitive: { shape: 'capsule', radius: 0.35, height: 1.8 }, transform: { position: [0, 0.9, 0] }, components: { character: {} } };
/** The hero is modelled facing +Z and starts facing +X: a view settled too early looks the wrong way. */
const START = { id: 'Start', transform: { position: [2, 0.9, 1], rotation: facing(EAST) }, components: { spawn: {} } };

async function make({ camera = {}, title = true, start = START, eye = null, ...manifest } = {}) {
	const registry = new Registry();
	for (const install of [installInput, installPhysics, installRules, installGameplay, installCharacter, installCamera]) install(registry);
	const scene = new THREE.Scene();
	if (eye) scene.add(eye);
	const game = new Game(
		{ format: 'mixar.game/1', screens: { title }, camera, entities: [GROUND, HERO, start].filter(Boolean), ...manifest },
		{ registry, scene, platform: { nodes: new Map(eye ? [['Eye', eye]] : []), cameras: eye ? [eye] : [] } },
	);
	await game.init();
	// The title's view goes slowly round the player.
	for (let i = 0; i < 40; i++) game.frame(FRAME);
	return game;
}
const frames = (game, seconds, each = null) => {
	for (let i = 0; i < Math.round(seconds / FRAME); i++) {
		game.frame(FRAME);
		if (each) each();
	}
};
const apart = (a, b) => Math.abs(wrapAngle(a - b));
/** Which way the camera that draws the picture looks. */
const drawn = (game) => {
	const direction = game.camera.active.getWorldDirection(new THREE.Vector3());
	return Math.atan2(direction.x, direction.z);
};
/** How far the player is to the side of a line from `from` along `heading`, and how far along it. */
const offLine = (game, from, heading) => {
	const { x, z } = game.player.position.clone().sub(from);
	return { side: Math.abs(x * Math.cos(heading) - z * Math.sin(heading)), ahead: x * Math.sin(heading) + z * Math.cos(heading) };
};

const NORTH = Math.PI; // -Z, up the screen from above
const VIEWS = [
	['third_person', {}, EAST],
	['first_person', {}, EAST],
	['chase', {}, EAST],
	['top_down', {}, NORTH],
	['top_down', { heading: 30, tilt: 0.5 }, NORTH + Math.PI / 6],
];

test('`yaw` is where the view comes to rest from the moment play starts, with a title or without', LIMIT, async () => {
	for (const [mode, options, want] of VIEWS) {
		for (const title of [true, false]) {
			const what = `${mode} ${JSON.stringify(options)}, title ${title}`;
			const game = await make({ camera: { mode, ...options }, title });
			game.start();
			// Before any frame: the first fixed steps read it.
			assert.ok(apart(game.camera.yaw, want) < 1e-6, `${what}: ${game.camera.yaw}`);
			let most = 0;
			frames(game, 1.5, () => {
				assert.ok(apart(game.camera.yaw, want) < 1e-6, `${what}, later: ${game.camera.yaw}`);
				most = Math.max(most, apart(drawn(game), want));
			});
			assert.ok(title ? most > 0.3 : most < 0.01, `${what}: the drawn camera was ${most} off`);
			assert.ok(apart(drawn(game), want) < 0.01, `${what}: it ends there`);
			assert.deepEqual(game.errors, []);
		}
	}
});

test('it follows a look round, not a shake', LIMIT, async () => {
	const game = await make({ title: false });
	game.start();
	frames(game, 0.2);
	game.camera.shake(1);
	let most = 0;
	frames(game, 0.3, () => {
		assert.ok(apart(game.camera.yaw, EAST) < 1e-6);
		most = Math.max(most, apart(drawn(game), EAST));
	});
	assert.ok(most > 0.005, `shaken by ${most}`);
	frames(game, 1);
	game.input.setVirtual('look_x', 1);
	frames(game, 0.4);
	game.input.setVirtual('look_x', null);
	assert.ok(wrapAngle(game.camera.yaw - EAST) < -0.5, 'to the right');
	assert.ok(apart(game.camera.yaw, drawn(game)) < 1e-6);
});

test('a change of mode counts at once, while the picture still glides', LIMIT, async () => {
	const game = await make({ title: false });
	game.start();
	frames(game, 0.2);
	game.camera.setMode('top_down', { heading: 90 });
	const want = NORTH + Math.PI / 2;
	assert.ok(apart(game.camera.yaw, want) < 1e-6);
	game.frame(FRAME);
	assert.ok(apart(drawn(game), want) > 1, 'gliding');
	frames(game, 0.8);
	assert.ok(apart(drawn(game), want) < 0.01);
});

test('a fixed camera: the way it looks, or up the screen from straight above; tracking, towards the target', LIMIT, async () => {
	const eye = new THREE.PerspectiveCamera(40);
	eye.position.set(0, 30, 0);
	// Straight down, turned a quarter: +X is up the screen.
	eye.up.set(1, 0, 0);
	eye.lookAt(0, 0, 0);
	const above = await make({ camera: { mode: 'fixed' }, eye });
	above.start();
	assert.ok(apart(above.camera.yaw, EAST) < 1e-6, String(above.camera.yaw));

	const aside = new THREE.PerspectiveCamera(40);
	aside.position.set(-8, 5, 1);
	aside.lookAt(0, 0, 9);
	const still = await make({ camera: { mode: 'fixed' }, eye: aside });
	still.start();
	assert.ok(apart(still.camera.yaw, Math.PI / 4) < 1e-6);
	still.camera.setMode('fixed', { track: true });
	// The hero is at [2, 1] and the camera at [-8, 1].
	assert.ok(apart(still.camera.yaw, EAST) < 1e-6);
});

test('a start far from what the title showed is cut to, a near one glided to', LIMIT, async () => {
	for (const [x, glides] of [[2, true], [150, false]]) {
		const game = await make({ start: { ...START, transform: { ...START.transform, position: [x, 0.9, 1] } } });
		game.start();
		game.frame(FRAME);
		const away = game.camera.active.position.distanceTo(game.player.position);
		assert.ok(away < 9, `${away} m away`);
		assert.equal(apart(drawn(game), EAST) > 0.5, glides);
	}
});

test('the win screen starts from the way the game looked, and coming back then does not end it', LIMIT, async () => {
	const game = await make({ title: false });
	game.start();
	game.input.setVirtual('look_x', 1);
	frames(game, 0.4);
	game.input.setVirtual('look_x', null);
	const { yaw } = game.camera;
	game.win();
	assert.ok(apart(game.camera.yaw, yaw) < 1e-6);
	game.frame(FRAME);
	assert.ok(apart(drawn(game), yaw) < 0.02);
	// Glided in, it has only gone round a little: 0.2 radians a second.
	frames(game, 1.5);
	assert.ok(apart(drawn(game), yaw + 0.3) < 0.03, `${wrapAngle(drawn(game) - yaw)} round`);
	game.rules.respawn();
	game.frame(FRAME);
	const from = drawn(game);
	frames(game, 2);
	assert.ok(apart(drawn(game), from) > 0.3, 'still going round');
});

test('a character held forward or back walks a straight line from the first step after a start', LIMIT, async () => {
	for (const [mode, options, forward] of VIEWS) {
		for (const title of [true, false]) {
			for (const way of [1, -1]) {
				const game = await make({ camera: { mode, ...options }, title });
				const heading = way > 0 ? forward : forward + Math.PI;
				game.start();
				const from = game.player.position.clone();
				game.input.setVirtual('move_y', way);
				// A step before the first frame is drawn, as it may well happen.
				game.step(1);
				let worst = 0;
				// A chase camera swings round behind whoever comes towards it, and then "back" is another way: its first half second.
				frames(game, mode === 'chase' && way < 0 ? 0.1 : 3, () => (worst = Math.max(worst, offLine(game, from, heading).side)));
				const { ahead } = offLine(game, from, heading);
				assert.ok(worst < 0.05, `${mode} ${JSON.stringify(options)}, title ${title}, ${way}: ${worst} m to the side`);
				if (!(mode === 'chase' && way < 0)) assert.ok(ahead > 10, `${ahead} m on`);
				assert.deepEqual(game.errors, []);
			}
		}
	}
});

test('the same after a respawn, whichever step of a frame it falls in', LIMIT, async () => {
	for (const mode of ['third_person', 'first_person', 'top_down']) {
		for (const way of [1, -1]) {
			for (const turn of [0, 1, 2]) {
				const game = await make({ camera: { mode }, title: false });
				game.start();
				game.input.setVirtual('move_y', way);
				game.input.setVirtual('look_x', 1);
				frames(game, 0.5);
				game.input.setVirtual('look_x', null);
				frames(game, 0.5);
				// A slow frame of three steps and a bit, so what is drawn is partly turned already: put back after one of the three.
				const { fixedStep } = game;
				let steps = 0;
				game.fixedStep = function () {
					const done = fixedStep.call(this);
					if (steps++ === turn) this.rules.respawn();
					return done;
				};
				game.frame(3.6 * game.time.fixedDt);
				assert.equal(steps, 3);
				const from = new THREE.Vector3(...START.transform.position);
				const heading = (mode === 'top_down' ? NORTH : EAST) + (way > 0 ? 0 : Math.PI);
				let worst = 0;
				frames(game, 2, () => (worst = Math.max(worst, offLine(game, from, heading).side)));
				assert.ok(worst < 0.05, `${mode}, ${way}, step ${turn}: ${worst} m to the side`);
				assert.ok(offLine(game, from, heading).ahead > 6);
			}
		}
	}
});
