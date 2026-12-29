// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { CameraSystem, install as installCamera } from '../../src/camera/index.js';
import { cycleOf } from '../../src/camera/camera.js';
import { HeightFollower, Shake, directionOf, fitFov, wrapAngle } from '../../src/camera/math.js';
import { Component } from '../../src/core/component.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { install as installInput } from '../../src/input/index.js';
import { FakePhysics, near } from '../gameplay/fixtures.mjs';

class Car extends Component {
	static type = 'vehicle';
	static defaults = { forward: '+z' };
}
class Walker extends Component {
	static type = 'character';
	static defaults = { height: 1.8 };
}

const CAR = { id: 'Car', tags: ['player'], primitive: { shape: 'box', size: [1.8, 1.4, 4.4] }, transform: { position: [0, 0.7, 0] }, components: { vehicle: {} } };
const MAN = { id: 'Man', tags: ['player'], primitive: { shape: 'box', size: [0.6, 1.8, 0.6] }, transform: { position: [0, 0.9, 0] }, components: { character: {} } };

/** A game with a camera under Node: the system needs no canvas, only the frame loop. */
async function make(manifest, { start = true, platform = {} } = {}) {
	const registry = new Registry();
	installInput(registry);
	installCamera(registry);
	registry.registerSystem(FakePhysics);
	registry.registerComponent(Car);
	registry.registerComponent(Walker);
	const game = new Game({ format: 'mixar.game/1', screens: { title: false }, ...manifest }, { registry, scene: new THREE.Scene(), platform });
	game.reportError = game.reportError.bind(game);
	await game.init();
	if (start) game.start();
	return game;
}
const quiet = async (fn) => {
	const { error } = console;
	console.error = () => {};
	try {
		return await fn();
	} finally {
		console.error = error;
	}
};
const deg = THREE.MathUtils.degToRad;
const facing = (game) => game.camera.active.getWorldDirection(new THREE.Vector3());

/** Drive `speed` m/s along the way the car faces, turning `rate` rad/s, for `seconds` of frames of `dt`. */
function drive(game, { speed, rate = 0, climb = 0, seconds = 3, dt = 1 / 60 }) {
	const { object3d } = game.player;
	const away = [];
	for (let t = 0; t < seconds; t += dt) {
		object3d.rotateY(rate * dt);
		object3d.position.addScaledVector(new THREE.Vector3(0, 0, 1).applyQuaternion(object3d.quaternion), speed * dt);
		object3d.position.y += climb * dt;
		game.frame(dt);
		away.push(game.camera.active.position.distanceTo(object3d.position));
	}
	return away;
}

test('angles: headings, wrapping, a height that climbs with no lag, a narrow screen', () => {
	assert.ok(directionOf(Math.PI / 2).distanceTo(new THREE.Vector3(1, 0, 0)) < 1e-9);
	assert.ok(Math.abs(wrapAngle(Math.PI * 3.5) + Math.PI / 2) < 1e-9);
	const height = new HeightFollower();
	height.snap(0);
	for (let i = 1; i <= 240; i++) height.follow((i / 60) * 8, 1 / 60);
	assert.ok(Math.abs(height.value - 32) < 0.05, String(height.value));
	assert.equal(fitFov(55, 16 / 9), 55);
	assert.ok(fitFov(55, 0.5) > 80 && fitFov(55, 0.5) <= 90);
});

test('chase sits behind the car, above it, looking forward', async () => {
	const game = await make({ entities: [CAR] });
	game.frame(1 / 60);
	const { active } = game.camera;
	assert.equal(game.camera.mode, 'chase');
	assert.ok(active.position.z < -5 && active.position.z > -9, String(active.position.z));
	assert.ok(Math.abs(active.position.x) < 1e-6);
	assert.ok(active.position.y > 1.5 && active.position.y < 3.5, String(active.position.y));
	assert.ok(facing(game).z > 0.95);
	// The car is in the middle of the picture, below the horizon.
	const seen = game.player.object3d.position.clone().project(active);
	assert.ok(Math.abs(seen.x) < 0.05 && seen.y < 0 && seen.y > -0.6, JSON.stringify(seen));
});

test('chase never falls behind at speed, at any frame rate', async () => {
	for (const dt of [1 / 30, 1 / 60, 1 / 144]) {
		const game = await make({ entities: [CAR], camera: { distance: 6.5, height: 2.2, fov: 55 } });
		game.frame(dt);
		const rest = game.camera.active.position.distanceTo(game.player.object3d.position);
		const { fov } = game.camera.active;
		const away = drive(game, { speed: 60, climb: 4, dt });
		const most = Math.max(...away);
		// The view stretches 12% at full speed; nothing more is allowed on top of it.
		assert.ok(most < rest * 1.12 + 0.35, `${most} from ${rest} at dt ${dt}`);
		assert.ok(game.camera.active.fov > fov + 8, 'a fast car widens the view');
	}
});

test('chase swings round late in a corner and settles behind again', async () => {
	const game = await make({ entities: [CAR] });
	drive(game, { speed: 20, rate: 1, seconds: 1.5 });
	const view = Math.atan2(facing(game).x, facing(game).z);
	const { heading } = game.camera._subject;
	const lag = wrapAngle(heading - view);
	assert.ok(lag > 0.05 && lag < 0.6, String(lag));
	drive(game, { speed: 20, seconds: 2.5 });
	assert.ok(Math.abs(wrapAngle(game.camera._subject.heading - game.camera.yaw)) < 0.03);
});

test('a model that points the other way is still seen from behind', async () => {
	const game = await make({ entities: [{ ...CAR, components: { vehicle: { forward: '-z' } } }] });
	game.frame(1 / 60);
	assert.ok(game.camera.active.position.z > 5);
	assert.ok(facing(game).z < -0.95);
});

test('a jump of the target cuts; a wall pulls the camera in and lets it out gently', async () => {
	const game = await make({ entities: [CAR] });
	drive(game, { speed: 10, seconds: 0.5 });
	game.player.object3d.position.set(500, 0.7, 500);
	game.frame(1 / 60);
	const away = () => game.camera.active.position.distanceTo(game.player.object3d.position);
	const free = away();
	assert.ok(free < 10, String(free));

	const wall = { entity: null, distance: 2 };
	const asked = [];
	game.physics.raycast = (origin, direction, most, options) => {
		asked.push(options);
		return wall;
	};
	game.frame(1 / 60);
	const near = away();
	assert.ok(near < 2.4, String(near));
	assert.deepEqual([asked[0].exclude.id, asked[0].sensors], ['Car', false]);
	game.physics.raycast = () => null;
	game.frame(1 / 60);
	assert.ok(away() < near + 1, 'no jump back out');
	for (let i = 0; i < 180; i++) game.frame(1 / 60);
	assert.ok(Math.abs(away() - free) < 0.2);
});

test('third person turns with the look input: right is right, up is up', async () => {
	const game = await make({ entities: [MAN] });
	game.frame(1 / 60);
	assert.equal(game.camera.mode, 'third_person');
	assert.equal(game.input.pointerMode, 'lock');
	const before = game.camera.yaw;
	game.input.setVirtual('look_x', 1);
	for (let i = 0; i < 20; i++) game.frame(1 / 60);
	// Facing +Z, right is -X: a smaller heading.
	assert.ok(wrapAngle(game.camera.yaw - before) < -0.5);
	game.input.setVirtual('look_x', null);
	const level = facing(game).y;
	game.input.setVirtual('look_y', 1);
	for (let i = 0; i < 10; i++) game.frame(1 / 60);
	assert.ok(facing(game).y > level + 0.2);
});

test('first person: eye height, no body in the way, and the body back afterwards', async () => {
	const game = await make({ entities: [MAN], camera: { mode: 'first_person' } });
	game.frame(1 / 60);
	const { active } = game.camera;
	assert.ok(Math.abs(active.position.y - 1.656) < 0.01, String(active.position.y));
	assert.ok(facing(game).z > 0.999);
	assert.equal(game.player.object3d.visible, false);
	game.camera.setMode('third_person');
	game.frame(1 / 60);
	assert.equal(game.player.object3d.visible, true);
});

test('first person in a car rides with it, forwards', async () => {
	for (const forward of ['+z', '-z', '+x']) {
		const size = forward === '+x' ? [4.4, 1.4, 1.8] : [1.8, 1.4, 4.4];
		const game = await make({ entities: [{ ...CAR, primitive: { shape: 'box', size }, components: { vehicle: { forward } } }], camera: { mode: 'first_person' } });
		game.frame(1 / 60);
		const way = { '+z': [0, 0, 1], '-z': [0, 0, -1], '+x': [1, 0, 0] }[forward];
		assert.ok(facing(game).distanceTo(new THREE.Vector3(...way)) < 1e-6, forward);
		assert.equal(game.player.object3d.visible, true);
		const ahead = game.camera.active.position.clone().sub(game.player.position).dot(new THREE.Vector3(...way));
		assert.ok(ahead > 0.5 && ahead < 2.2, String(ahead));
	}
});

test('top down keeps the world the same way up; fixed takes the scene\'s camera', async () => {
	const top = await make({ entities: [MAN], camera: { mode: 'top_down' } });
	top.frame(1 / 60);
	assert.ok(facing(top).y < -0.9);
	assert.ok(facing(top).z < 0, 'up the screen is -Z');
	const node = new THREE.Object3D();
	const eye = new THREE.PerspectiveCamera(33);
	node.add(eye);
	node.position.set(4, 5, 6);
	node.rotation.y = deg(90);
	const fixed = await make({ entities: [MAN], camera: { mode: 'fixed', node: 'Cam' } }, { platform: { nodes: new Map([['Cam', node]]) } });
	fixed.frame(1 / 60);
	const { active } = fixed.camera;
	assert.deepEqual(active.position.toArray(), [4, 5, 6]);
	assert.ok(facing(fixed).distanceTo(new THREE.Vector3(-1, 0, 0)) < 1e-6);
	assert.ok(Math.abs(active.fov - 33) < 1e-6 || active.aspect < 1.25);
});

test('a field of view the game asks for is used in every mode, 55 as well; null is automatic', async () => {
	const node = new THREE.Object3D();
	node.add(new THREE.PerspectiveCamera(33));
	const platform = { nodes: new Map([['Cam', node]]) };
	const fovOf = async (camera) => {
		const game = await make({ entities: [MAN], camera }, { platform });
		game.camera.active.aspect = 16 / 9;
		game.frame(1 / 60);
		return Math.round(game.camera._rig.view.fov * 10) / 10;
	};
	for (const mode of ['third_person', 'first_person', 'orbit', 'top_down', 'fixed']) {
		for (const fov of [55, 80]) assert.equal(await fovOf({ mode, fov, node: 'Cam' }), fov, `${mode} ${fov}`);
	}
	assert.equal(await fovOf({ mode: 'first_person' }), 68);
	assert.equal(await fovOf({ mode: 'first_person', fov: null }), 68);
	assert.equal(await fovOf({ mode: 'third_person', fov: null }), 55);
	assert.equal(await fovOf({ mode: 'fixed', node: 'Cam', fov: null }), 33);
});

test('heading and pitch are degrees in every mode that takes them', async () => {
	const look = async (camera) => {
		const game = await make({ entities: [MAN], camera });
		game.frame(1 / 60);
		return facing(game);
	};
	for (const mode of ['orbit', 'third_person']) {
		const flat = await look({ mode, heading: 90, pitch: 0, auto: 0 });
		assert.ok(flat.distanceTo(new THREE.Vector3(1, 0, 0)) < 0.01, `${mode}: along +X, ${flat.toArray()}`);
		const down = await look({ mode, heading: 0, pitch: 30, auto: 0 });
		assert.ok(near(down.y, -0.5, 0.01) && down.z > 0.86, `${mode}: ${down.toArray()}`);
	}
	const map = await look({ mode: 'top_down', heading: 90 });
	assert.ok(map.x < -0.3 && Math.abs(map.z) < 0.01, `up the screen is -X: ${map.toArray()}`);
});

test('the camera button goes round the views that make sense, once per press', async () => {
	const game = await make({ entities: [CAR] });
	const modes = [];
	for (let i = 0; i < 4; i++) {
		game.input.press('KeyC');
		for (let n = 0; n < 5; n++) game.frame(1 / 30);
		game.input.release('KeyC');
		game.frame(1 / 30);
		modes.push(game.camera.mode);
	}
	assert.deepEqual(modes, ['first_person', 'top_down', 'chase', 'first_person']);
	assert.deepEqual(cycleOf('fixed', null), ['fixed']);
	assert.deepEqual(cycleOf('chase', null, ['chase', 'nope', 'orbit']), ['chase', 'orbit']);
});

test('no player, no scene: still a camera; a wrong mode or node is an error with the choices', async () => {
	const empty = await make({ entities: [] });
	empty.frame(1 / 60);
	assert.equal(empty.camera.mode, 'orbit');
	assert.ok(empty.camera.active.position.toArray().every(Number.isFinite));
	await quiet(async () => {
		const odd = await make({ entities: [MAN], camera: { mode: 'isometric' } });
		assert.equal(odd.camera.mode, 'third_person');
		assert.match(odd.errors[0].message, /no mode "isometric" \(chase, third_person/);
		odd.camera.setMode('fixed', { node: 'Nope' });
		assert.match(odd.errors[1].message, /no "Nope"/);
		assert.equal(odd.camera.mode, 'third_person');
	});
});

test('behind the title the camera turns slowly round the player, then glides to its place', async () => {
	const game = await make({ entities: [CAR], screens: { title: true } }, { start: false });
	game.frame(1 / 60);
	const before = game.camera.active.position.clone();
	for (let i = 0; i < 60; i++) game.frame(1 / 60);
	assert.ok(game.camera.active.position.distanceTo(before) > 0.3);
	const last = game.camera.active.position.clone();
	game.start();
	game.frame(1 / 60);
	assert.ok(game.camera.active.position.distanceTo(last) < 0.5, 'no cut');
	for (let i = 0; i < 80; i++) game.frame(1 / 60);
	assert.ok(game.camera.active.position.z < -5);
});

test('shake fades out, and a paused game holds the view still', async () => {
	const shake = new Shake();
	shake.add(5);
	assert.equal(shake.trauma, 1);
	assert.ok(shake.update(0.05).some((angle) => angle !== 0));
	for (let i = 0; i < 60; i++) shake.update(1 / 60);
	assert.deepEqual(shake.update(1 / 60), [0, 0, 0]);
	const game = await make({ entities: [CAR] });
	game.frame(1 / 60);
	game.pause();
	const before = game.camera.active.matrixWorld.clone();
	game.input.setVirtual('look_x', 1);
	game.frame(1 / 60);
	assert.ok(before.equals(game.camera.active.matrixWorld));
	assert.equal(game.camera instanceof CameraSystem, true);
});
