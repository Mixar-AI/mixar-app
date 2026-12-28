// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Component, Game, Registry, System } from '../../src/index.js';

class Mover extends Component {
	static type = 'mover_test';
	static defaults = { speed: 2 };
	fixedUpdate(dt) {
		this.entity.position.x += this.props.speed * dt;
	}
	snapshot() {
		return { x: this.entity.position.x };
	}
}
class Broken extends Component {
	static type = 'broken_test';
	update() {
		throw new Error('boom');
	}
}
class Counter extends System {
	static id = 'counter_test';
	static runsWhenPaused = true;
	frames = 0;
	stepped = 0;
	update() {
		this.frames += 1;
	}
	postPhysics() {
		this.stepped += 1;
	}
}

function make(entities) {
	const registry = new Registry();
	registry.registerComponent(Mover);
	registry.registerComponent(Broken);
	registry.registerSystem(Counter);
	registry.registerAction('add_score', (game, { value = 1 }) => game.vars.add('score', value));
	return new Game({ format: 'mixar.game/1', entities }, { registry, headless: true, scene: new THREE.Scene() });
}

test('a headless game steps fixed updates only while playing', async () => {
	const game = make([{ id: 'A', primitive: { shape: 'box' }, components: { mover_test: { speed: 3 } } }]);
	await game.init();
	assert.equal(game.state, 'ready');
	assert.equal(game.step(120), 0);
	game.start();
	assert.equal(game.step(120), 120);
	assert.ok(Math.abs(game.find('A').position.x - 3) < 1e-6);
	assert.equal(game.systems.get('counter_test').stepped, 120);
	game.pause();
	game.frame(0.5);
	assert.equal(game.time.steps, 120);
	assert.equal(game.systems.get('counter_test').frames, 1);
	assert.deepEqual(game.snapshot().entities[0].components.mover_test, { x: game.find('A').position.x });
});

test('a throwing component is logged once and switched off', async () => {
	const game = make([{ id: 'B', components: { broken_test: {} } }]);
	await game.init();
	game.start();
	game.frame(1 / 60);
	game.frame(1 / 60);
	assert.equal(game.errors.length, 1);
	assert.equal(game.errors[0].where, 'B.broken_test.update');
});

test('actions, vars, spawn and destroy', async () => {
	const game = make([
		{ id: 'Root', transform: { position: [0, 1, 0] } },
		{ id: 'Child', parent: 'Root', primitive: { shape: 'sphere' }, components: { mover_test: {} } },
	]);
	const seen = [];
	game.on('var_changed', (change) => seen.push(change.value));
	await game.init();
	game.start();
	game.runActions([{ do: 'add_score', value: 5 }, { do: 'nope' }]);
	assert.deepEqual(seen, [5]);
	assert.equal(game.errors.length, 1);
	const copy = game.spawn('Child', { position: [4, 0, 0] });
	await Promise.resolve();
	assert.equal(copy.id, 'Child#1');
	assert.equal(game.find('Child').object3d.parent, game.find('Root').object3d);
	game.step(60);
	assert.ok(copy.position.x > 4.9);
	copy.destroy();
	assert.equal(game.find('Child#1'), null);
});
