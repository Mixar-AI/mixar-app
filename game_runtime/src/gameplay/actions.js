// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { place, resolvePlace, resolveTarget } from './util.js';

const missing = (target) => (target === 'parent' ? 'there is no entity above the one that has this list' : `nothing in the game is called "${target}"`);

/** The entity an action works on. `other` is the default; a list with no visitor (`on_win`) means the player. */
function targetOf(game, action, context) {
	const target = resolveTarget(game, action.target, context) || (action.target === undefined ? game.player : null);
	if (!target) throw new Error(`"${action.do}": ${missing(action.target ?? 'other')}`);
	return target;
}

/** Whether an action is for the player of a game that has none (`"player": false`), by name or in a list about nobody (`on_win`): there is nobody to move. Anything else that is not there is still an error. */
const forNobody = (game, { target }, { entity, other }) => !game.player && (target === 'player' || (target === undefined && !entity && !other));

/** As `targetOf`, for actions that would be a nasty surprise on the player: they need a target or a visitor. */
function strictTargetOf(game, action, context) {
	const target = resolveTarget(game, action.target, context);
	if (!target) throw new Error(`"${action.do}" needs a \`target\`${action.target ? `: ${missing(action.target)}` : ''}`);
	return target;
}

const number = (value, fallback) => (Number.isFinite(Number(value)) && value !== null && value !== '' ? Number(value) : fallback);

/** Every action a manifest's lists can run, by name (docs/modules/game-engine.md, section 5). */
export const ACTIONS = {
	add_score(game, { value, var: name = 'score' }) {
		game.vars.add(name, number(value, 1));
	},
	set_var(game, { name, value }) {
		if (!name) throw new Error('"set_var" needs a `name`');
		game.vars.set(name, value);
	},
	add_var(game, { name, value }) {
		if (!name) throw new Error('"add_var" needs a `name`');
		game.vars.add(name, number(value, 1));
	},
	win(game, { message }) {
		game.win(message ? { message } : {});
	},
	lose(game, { message }) {
		game.lose(message ? { message } : {});
	},
	respawn(game, action, context) {
		// `on_zero` has what did the damage as `other`: nobody means to put the lava back.
		const fallen = action.target === undefined && context.entity?.get('health')?.value === 0 ? context.entity : null;
		if (!fallen && forNobody(game, action, context)) return;
		game.rules?.respawn(fallen || targetOf(game, action, context));
	},
	teleport(game, action, context) {
		const to = resolvePlace(game, action.to, context);
		if (!to) throw new Error(`"teleport": \`to\` is [x, y, z] or an entity id, not "${action.to}"`);
		if (forNobody(game, action, context)) return;
		place(game, targetOf(game, action, context), to);
	},
	message(game, { text = '', seconds }) {
		game.emit('message', { text: String(text), seconds: number(seconds, 3) });
	},
	play_sound(game, { name, volume, rate }) {
		game.audio?.play(name, { volume: number(volume, 1), rate: number(rate, 1) });
	},
	set_active(game, action, context) {
		strictTargetOf(game, action, context).setActive(action.active !== false);
	},
	destroy(game, action, context) {
		game.destroy(strictTargetOf(game, action, context));
	},
	spawn(game, action, context) {
		const at = action.at === undefined ? null : resolvePlace(game, action.at, context);
		if (action.at !== undefined && !at) throw new Error(`"spawn": \`at\` is [x, y, z] or an entity id, not "${action.at}"`);
		const source = game.find(action.source);
		const options = {};
		if (at && source) {
			// `spawn` puts the copy beside its source, in the same parent.
			const { parent } = source.object3d;
			if (parent) {
				parent.updateWorldMatrix(true, false);
				parent.worldToLocal(at.position);
			}
			options.position = at.position.toArray();
		}
		const copy = game.spawn(action.source, options);
		// A prefab is switched off; its copies are not.
		if (copy) copy.setActive(true);
	},
	emit(game, { event, data }, context) {
		if (!event) throw new Error('"emit" needs an `event`');
		game.emit(event, { ...(data && typeof data === 'object' ? data : data === undefined ? {} : { value: data }), entity: context.entity || null, other: context.other || null });
	},
	restart(game) {
		game.restart();
	},
	set_camera(game, { do: _do, mode, ...options }) {
		game.camera?.setMode(mode, options);
	},
};
