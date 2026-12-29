// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { ScriptComponent } from '../../src/core/script.js';
import { System } from '../../src/core/system.js';

/** Stands in for the input system: only `setVirtual` feeds it, as under Node the real one. */
export class FakeInput extends System {
	static id = 'input';
	static order = 10;
	values = new Map();
	before = new Map();
	axis(name) {
		return Number(this.values.get(name) || 0);
	}
	down(name) {
		return this.axis(name) > 0.5;
	}
	pressed(name) {
		return this.down(name) && !(this.before.get(name) > 0.5);
	}
	released(name) {
		return !this.down(name) && this.before.get(name) > 0.5;
	}
	setVirtual(name, value) {
		if (value === null) this.values.delete(name);
		else this.values.set(name, value);
	}
	postPhysics() {
		this.before = new Map(this.values);
	}
}

/** For every test that steps a game: `test(name, LIMIT, fn)`. */
export const LIMIT = { timeout: 15_000 };

/**
 * What a ray met, by name, or null. A failed `assert.equal(hit, null)` prints the hit, its entity and so the whole game, and
 * compares that line by line for minutes: never hand an assertion anything that leads to an entity.
 */
export const struck = (hit) => (hit ? hit.entity.id : null);

/**
 * A headless game with these packages installed, initialised and started. `nodes`: Map of name -> Object3D, put in the scene.
 * `scripts`: file name -> Behaviour class, for entities with a `script` component.
 */
export async function play(entities, { installs, nodes = new Map(), settings = {}, animations = [], start = true, prepare = null, scripts = null } = {}) {
	const registry = new Registry();
	registry.registerSystem(FakeInput);
	for (const install of installs) install(registry);
	if (scripts) registry.registerComponent(ScriptComponent);
	const scene = new THREE.Scene();
	for (const node of nodes.values()) if (!node.parent) scene.add(node);
	const game = new Game({ format: 'mixar.game/1', settings, entities }, { registry, headless: true, scene, platform: { nodes, animations, importScript: async (src) => ({ default: scripts[src] }) } });
	// node:test can't stop a test that steps without a pause, so the clock is read here too.
	const until = performance.now() + LIMIT.timeout;
	const fixedStep = game.fixedStep.bind(game);
	game.fixedStep = () => {
		if (performance.now() > until) throw new Error(`Still stepping after ${LIMIT.timeout / 1000} s`);
		return fixedStep();
	};
	if (prepare) prepare(game);
	await game.init();
	if (start) game.start();
	return game;
}

/** A square of land as a mesh. `height(x, z)`; `flipped` winds it to face down. */
export function land(size, cells, height = () => 0, flipped = false) {
	const positions = [];
	const index = [];
	const step = size / cells;
	for (let z = 0; z <= cells; z++) for (let x = 0; x <= cells; x++) positions.push(x * step - size / 2, height(x * step - size / 2, z * step - size / 2), z * step - size / 2);
	for (let z = 0; z < cells; z++) {
		for (let x = 0; x < cells; x++) {
			const a = z * (cells + 1) + x;
			const c = a + cells + 1;
			if (flipped) index.push(a, a + 1, c, a + 1, c + 1, c);
			else index.push(a, c, a + 1, a + 1, c, c + 1);
		}
	}
	const geometry = new THREE.BufferGeometry();
	geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
	geometry.setIndex(index);
	const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial());
	mesh.name = 'Land';
	return mesh;
}

export const GROUND = { id: 'Ground', primitive: { shape: 'plane', size: [2000, 1, 2000] }, components: { body: {} } };
export const near = (a, b, tolerance = 0.02) => Math.abs(a - b) <= tolerance;
