// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { install as installCharacter } from '../../src/character/index.js';
import { install as installPhysics } from '../../src/physics/index.js';
import { GROUND, play } from '../physics/helpers.mjs';

export const STEP = 1 / 120;
export const BOX = (id, size, position, extra = {}) => ({ id, primitive: { shape: 'box', size }, transform: { position }, components: { body: {} }, ...extra });

/** A game with a 1.8 m capsule of a person in it, whose origin is at its middle, on flat ground unless told otherwise. */
export async function walk(props = {}, { more = [], ground = GROUND, at = [0, 0.9, 0], settle = 0.5, body = null, ...options } = {}) {
	const person = body || { id: 'Hero', primitive: { shape: 'capsule', radius: 0.35, height: 1.8 } };
	const game = await play([ground, ...more, { ...person, tags: ['player'], transform: { position: at }, components: { character: props } }].filter(Boolean), { ...options, installs: [installPhysics, installCharacter] });
	if (game.errors.length) throw new Error(JSON.stringify(game.errors));
	const entity = game.find('Hero');
	game.step(Math.round(settle / STEP));
	return { game, entity, character: entity.get('character') };
}

/** Hold the controls for `seconds`. `each(t)` may return false to stop early. */
export function run(game, seconds, controls = {}, each = null) {
	for (let i = 0; i < Math.round(seconds / STEP); i++) {
		const now = typeof controls === 'function' ? controls(i * STEP) : controls;
		for (const name of ['move_x', 'move_y', 'jump', 'run']) game.input.setVirtual(name, now[name] ?? 0);
		game.step(1);
		if (each && each((i + 1) * STEP) === false) return;
	}
}

/** A view that looks along `direction`: what the camera system says of "forward" then. Straight down, -Z is up the screen. */
export function lookAlong(game, [x, y, z]) {
	const yaw = Math.abs(y) > 0.99 ? Math.PI : Math.atan2(x, z);
	Object.defineProperty(game, 'camera', { value: { yaw }, configurable: true });
}
