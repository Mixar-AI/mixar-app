// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// A canvas on a page, for tests of the mouse and fingers under Node: events go
// to the canvas and then to the window, as they bubble in a browser.

import * as THREE from 'three/webgpu';

import { install as installCamera } from '../../src/camera/index.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { install as installInput } from '../../src/input/index.js';
import { install as installUi } from '../../src/ui/index.js';
import { makePage } from '../ui/page.mjs';

/** Where the canvas is on the page: not in its corner, and twice as wide as high. */
export const BOX = { left: 100, top: 50, width: 800, height: 400 };

export function makeView() {
	const page = makePage();
	const canvas = new EventTarget();
	Object.assign(canvas, {
		style: {}, clientWidth: BOX.width, clientHeight: BOX.height, asked: 0, captured: [],
		getBoundingClientRect: () => BOX,
		requestPointerLock() {
			this.asked += 1;
			document.pointerLockElement = this;
			document.dispatchEvent(new Event('pointerlockchange'));
		},
		setPointerCapture(id) {
			this.captured.push(id);
		},
	});
	document.exitPointerLock = () => {
		document.pointerLockElement = null;
		document.dispatchEvent(new Event('pointerlockchange'));
	};
	const container = Object.assign(document.createElement('div'), { clientWidth: BOX.width, clientHeight: BOX.height });
	const send = (target, type, props) => target.dispatchEvent(Object.assign(new Event(type, { cancelable: true }), props));
	/** An event at a place in the view (-1..1, y up). `over`: false when something else on the page is under it. */
	const at = (type, x, y, { over = true, ...props } = {}) => {
		const place = { clientX: BOX.left + ((x + 1) / 2) * BOX.width, clientY: BOX.top + ((1 - y) / 2) * BOX.height };
		const event = { pointerType: 'mouse', pointerId: 1, button: 0, movementX: 0, movementY: 0, ...place, ...props };
		if (over) send(canvas, type, event);
		send(window, type, event);
	};
	return { canvas, container, at, restore: page.restore };
}

/** A game on that page, with the real input, camera and overlay. */
export async function makeGame(view, manifest = {}, { start = true, systems = [], components = [], installs = [], scripts = null, scene = new THREE.Scene(), platform = {} } = {}) {
	const registry = new Registry();
	for (const install of [installInput, installCamera, installUi, ...installs]) install(registry);
	for (const cls of systems) registry.registerSystem(cls);
	for (const cls of components) registry.registerComponent(cls);
	const game = new Game({ format: 'mixar.game/1', title: 'Test', entities: [], screens: { title: false }, ...manifest },
		{ registry, scene, platform: { canvas: view.canvas, container: view.container, ...platform } });
	await scripts?.(game); // the shell runs the global ones before `init`
	await game.init();
	if (start) game.start();
	return game;
}
