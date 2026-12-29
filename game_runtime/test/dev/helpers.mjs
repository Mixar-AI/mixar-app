// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Component } from '../../src/core/component.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { System } from '../../src/core/system.js';

/** Stands in for the input system: only what the bridge relies on. */
export class FakeInput extends System {
	static id = 'input';
	static order = 10;
	static runsWhenPaused = true;
	values = new Map();
	held = false;
	setVirtual(name, value) {
		if (value === null) this.values.delete(name);
		else this.values.set(name, value);
	}
	axis(name) {
		return this.held ? 0 : (this.values.get(name) ?? 0);
	}
}

/**
 * Moves like a physics body: simulated in the fixed step, written into the
 * object only once per frame. Fixed steps alone leave the object behind.
 */
export class Car extends Component {
	static type = 'vehicle';
	static defaults = { speed: 10 };
	at = 0;
	speed = 0;
	frames = 0;
	fixedUpdate(dt) {
		this.speed = this.game.input.axis('throttle') * this.props.speed;
		this.at += this.speed * dt;
	}
	update() {
		this.frames += 1;
		this.entity.position.z = this.at;
	}
	snapshot() {
		return { speed: this.speed, speed_kmh: this.speed * 3.6, grounded: true };
	}
}

export class Body extends Component {
	static type = 'body';
}

export class FakeRender extends System {
	static id = 'render';
	static order = 1000;
	static runsWhenPaused = true;
	backend = 'webgl2';
	drawn = 0;
	size = 1000;
	lateUpdate() {
		this.drawn += 1;
	}
	async renderOnce() {
		this.drawn += 1;
	}
	async captureFrame({ width, type, quality }) {
		const chars = Math.round(this.size * (width / 640) * quality);
		return { dataUrl: `data:${type};base64,${'A'.repeat(chars)}`, width, height: Math.round((width * 9) / 16) };
	}
}

export const ENTITIES = [
	{ id: 'Ground', primitive: { shape: 'plane' }, components: { body: {} } },
	{ id: 'Wall', primitive: { shape: 'box' }, components: { body: {} } },
	{ id: 'Car', tags: ['player'], primitive: { shape: 'box' }, components: { vehicle: {} } },
];

export async function makeGame({ entities = ENTITIES, systems = [FakeInput, FakeRender], components = [] } = {}) {
	const registry = new Registry();
	for (const cls of [Car, Body, ...components]) registry.registerComponent(cls);
	for (const cls of systems) registry.registerSystem(cls);
	const game = new Game({ format: 'mixar.game/1', player: 'Car', entities }, { registry, headless: true, scene: new THREE.Scene() });
	await game.init();
	return game;
}
