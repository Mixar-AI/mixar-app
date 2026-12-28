// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { isPickOf, pickAt } from '../camera/picking.js';

const isPlace = (value) => Array.isArray(value) && value.length === 2 && value.every(Number.isFinite);

/** Whether a step may ask for this: an entity's id, a place in the view `[x, y]`, or null to let go. */
export const isAim = (value) => value === null || value === undefined || isPlace(value) || (typeof value === 'string' && value !== '');

/** Put the pointer on an entity as it stands now, or on a place in the view. Returns `{ x, y, visible }`, or null when nothing is called that. */
export function pointAt(game, aim) {
	const { input, camera } = game;
	if (!input || typeof input.setPointer !== 'function') throw new Error('This game has no input system, so nothing can be aimed at');
	if (isPlace(aim)) {
		input.setPointer(...aim);
		const { x, y } = input.pointer;
		return { x, y, visible: true };
	}
	const entity = game.find(aim);
	if (!entity) return null;
	if (!camera || typeof camera.project !== 'function') throw new Error(`This page draws no view, so nothing can be aimed at "${aim}"`);
	const at = camera.project(entity);
	input.setPointer(at.x, at.y);
	return at;
}

/** Point, and say what is there: `{ aim, x, y, visible, under }`. `under` is the id of what a pick would find; `missing`: nothing is called that. */
export function takeAim(game, aim) {
	const at = pointAt(game, aim);
	if (!at) return { aim, missing: true };
	const { camera } = game;
	if (!camera || !camera.active || !game.scene) return { aim, ...at, under: null };
	const { x, y } = game.input.pointer;
	// Not `camera.pick`, which keeps what the game itself picked last.
	const pick = pickAt(game, camera.active, { x, y });
	const target = typeof aim === 'string' ? game.find(aim) : null;
	return { aim, ...at, under: isPickOf(pick, target) ? target.id : pick && pick.entity.id };
}
