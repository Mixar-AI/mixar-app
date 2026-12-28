// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// What of the renderer needs no GPU. The rest is checked in a browser with dev_server.mjs.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { FrameMonitor, PRESETS, lower, presetFromHint, resolvePreset } from '../../src/render/quality.js';
import { RenderSystem } from '../../src/render/render_system.js';
import { SunRig, shadowReach, sunDirection } from '../../src/render/sun.js';
import { makeDefaultCamera, viewFocus } from '../../src/render/view.js';

const near = (a, b, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} is not ${b}`);

test('quality follows the GPU unless the game says otherwise', () => {
	const hint = (gpu, more = {}) => ({ backend: 'webgpu', gpu, cores: 8, memoryGb: 8, mobile: false, ...more });
	assert.equal(presetFromHint(hint('apple metal-3')), 'high');
	assert.equal(presetFromHint(hint('intel iris xe')), 'medium');
	assert.equal(presetFromHint(hint('google swiftshader')), 'low');
	assert.equal(presetFromHint(hint('adreno', { mobile: true, backend: 'webgl2' })), 'low');
	assert.equal(presetFromHint(hint('nvidia', { cores: 4 })), 'medium');
	assert.equal(resolvePreset('low', hint('nvidia')), PRESETS.low);
	assert.equal(resolvePreset('auto', hint('nvidia')), PRESETS.high);
	assert.equal(lower('low'), 'low');
	assert.equal(lower('high'), 'medium');
});

test('slow frames are reported once, and gaps do not count', () => {
	const feed = (times) => {
		const monitor = new FrameMonitor({ skip: 5, sample: 20 });
		return times.map((ms) => monitor.add(ms)).filter(Boolean).length;
	};
	assert.equal(feed(Array(200).fill(40)), 1);
	assert.equal(feed(Array(200).fill(16.7)), 0);
	assert.equal(feed([...Array(5).fill(200), ...Array(40).fill(8)]), 0);
	assert.equal(feed(Array(200).fill(900)), 0);
});

test('the sun stands where its angles say', () => {
	near(sunDirection(90, 0).y, 1);
	near(sunDirection(0, 0).z, 1);
	near(sunDirection(0, 90).x, 1);
});

test('the shadow follows the focus in whole texels, from the right side', () => {
	const scene = new THREE.Scene();
	const rig = new SunRig(scene, { shadows: true, preset: PRESETS.medium });
	rig.setAngles({ elevation: 40, azimuth: 200, intensity: 3, color: '#ffffff' });
	const texel = (2 * shadowReach(7)) / PRESETS.medium.shadowMapSize;
	const before = new THREE.Vector3();
	for (let i = 0; i < 50; i++) {
		const focus = new THREE.Vector3(i * 0.013, 0, i * 0.4);
		rig.update(focus, 7);
		const { position, target } = rig.light;
		assert.ok(target.position.distanceTo(focus) < texel, 'the shadow is centred on the focus');
		const direction = position.clone().sub(target.position).normalize();
		near(direction.distanceTo(rig.direction), 0, 1e-6);
		if (i > 0) {
			// Moved by whole texels across the light's view: no crawling edges.
			const view = new THREE.Matrix4().lookAt(rig.direction, new THREE.Vector3(), new THREE.Vector3(0, 1, 0)).invert();
			const moved = target.position.clone().sub(before).applyMatrix4(view);
			for (const axis of ['x', 'y']) near(moved[axis] / texel, Math.round(moved[axis] / texel), 1e-3);
		}
		before.copy(target.position);
	}
	assert.equal(shadowReach(7.5, shadowReach(7)), shadowReach(7));
	assert.ok(shadowReach(40) > shadowReach(7));
	rig.dispose();
	assert.equal(scene.children.length, 0);
});

test('a light of the scene is copied, and hides with its object', () => {
	const scene = new THREE.Scene();
	const holder = new THREE.Group();
	const lamp = new THREE.DirectionalLight('#ff0000', 2);
	holder.rotation.x = -Math.PI / 2; // glTF lights shine along -Z: this one now shines straight down
	holder.add(lamp);
	scene.add(holder);
	const rig = new SunRig(scene, { shadows: true, preset: PRESETS.low });
	rig.follow(lamp);
	rig.update(new THREE.Vector3(), 10);
	near(rig.direction.y, 1);
	assert.equal(rig.light.intensity, 2);
	assert.equal(rig.light.color.getHexString(), 'ff0000');
	assert.ok(!lamp.layers.test(new THREE.PerspectiveCamera().layers));
	holder.visible = false;
	rig.update(new THREE.Vector3(), 10);
	assert.equal(rig.light.intensity, 0);
});

test('without a camera system there is still a view of the player', () => {
	const scene = new THREE.Scene();
	const mesh = new THREE.Mesh(new THREE.BoxGeometry(2, 1, 4));
	mesh.position.set(10, 0, 5);
	scene.add(mesh);
	scene.updateMatrixWorld(true);
	const game = { manifest: { camera: { fov: 50 } }, platform: {}, scene, player: { object3d: mesh }, camera: null, find: () => null };
	const camera = makeDefaultCamera(game);
	camera.updateMatrixWorld();
	const seen = mesh.position.clone().project(camera);
	near(seen.x, 0, 1e-3);
	near(seen.y, 0, 1e-3);
	const focus = new THREE.Vector3();
	near(viewFocus(game, camera, focus), camera.position.distanceTo(mesh.position), 1e-4);
	const own = new THREE.PerspectiveCamera(33);
	own.position.set(1, 2, 3);
	near(makeDefaultCamera({ ...game, platform: { cameras: [own] } }).position.y, 2);
});

test('the renderer is left out of a headless game', () => {
	assert.equal(RenderSystem.headless, false);
	assert.equal(RenderSystem.runsWhenPaused, true);
	assert.equal(RenderSystem.order, 1000);
});
