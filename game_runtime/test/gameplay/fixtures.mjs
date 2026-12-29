// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Component } from '../../src/core/component.js';
import { Game } from '../../src/core/game.js';
import { Registry } from '../../src/core/registry.js';
import { System } from '../../src/core/system.js';
import { install as installGameplay } from '../../src/gameplay/index.js';
import { install as installInput } from '../../src/input/index.js';
import { install as installRules } from '../../src/rules/index.js';

/** Physics that only remembers what it was asked. */
export class FakePhysics extends System {
	static id = 'physics';
	static order = 100;
	sensors = [];
	teleports = [];
	velocity = { x: 0, y: 0, z: 0 };
	ensureSensor(entity, options) {
		this.sensors.push({ id: entity.id, options });
	}
	teleport(entity, position, rotation) {
		this.teleports.push({ id: entity.id, position: position.toArray(), rotation: rotation.toArray() });
	}
	velocityOf() {
		return this.velocity;
	}
	setVelocity() {}
	raycast() {
		return null;
	}
	stepWorld() {}
}

export class FakeBody extends Component {
	static type = 'body';
	static defaults = { type: 'static' };
	init() {
		this.madeAs = this.props.type;
		this.entity.body = { made: this.props.type };
	}
}

/** A car that remembers its resets and what the controls told it. */
export class FakeVehicle extends Component {
	static type = 'vehicle';
	static defaults = { forward: '+z' };
	resets = [];
	resetPresses = 0;
	throttle = 0;
	handbrake = 0;
	reset(position, yaw) {
		this.resets.push({ position: position.toArray(), yaw });
		this.entity.position.copy(position);
	}
	fixedUpdate() {
		const { input } = this.game;
		this.throttle = input.axis('throttle');
		this.handbrake = input.axis('handbrake');
		if (input.pressed('reset')) this.resetPresses += 1;
	}
}

export class FakeAudio extends System {
	static id = 'audio';
	static order = 300;
	played = [];
	play(name) {
		this.played.push(name);
	}
}

/** A headless game with this package's systems and the fakes above, already playing unless `start` is false. */
export async function makeGame(manifest, { start = true, physics = true, storage = null } = {}) {
	const registry = new Registry();
	installInput(registry);
	installRules(registry);
	installGameplay(registry);
	if (physics) registry.registerSystem(FakePhysics);
	registry.registerSystem(FakeAudio);
	registry.registerComponent(FakeBody);
	registry.registerComponent(FakeVehicle);
	const game = new Game({ format: 'mixar.game/1', title: 'Test', ...manifest }, { registry, headless: true, scene: new THREE.Scene(), platform: { storage } });
	game.log = [];
	for (const name of ['checkpoint', 'lap', 'respawn', 'collected', 'message', 'state', 'restart']) game.on(name, (event) => game.log.push({ name, ...event }));
	await game.init();
	if (start) game.start();
	return game;
}

export const enter = (game, zone, other = 'Player') => game.find(zone).emit('trigger_enter', { other: game.find(other) });
export const exit = (game, zone, other = 'Player') => game.find(zone).emit('trigger_exit', { other: game.find(other) });
/** Walk through: in, a moment, and out. */
export const visit = (game, zone, other = 'Player') => {
	enter(game, zone, other);
	game.step(1);
	exit(game, zone, other);
};
export const seconds = (game, count) => game.step(Math.round(count * game.time.hz));
export const events = (game, name) => game.log.filter((event) => event.name === name);

export const PLAYER = { id: 'Player', tags: ['player'] };
export const near = (a, b, by = 1e-6) => Math.abs(a - b) <= by;
