// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { entitiesUnder } from './family.js';

/** More things than a small game ever has at once. A script that never stops making them is stopped here. */
export const MAX_ENTITIES = 3000;

/**
 * Keeps scripts from making things without end, which would freeze the page.
 *
 * A copy runs the scripts its source runs. If one of them copies that source
 * as it's set up (in `init`, in `start` or on `entity_created`), so does the
 * copy, and the copy's copy. `MAX_ENTITIES` alone is no help there: a thousand
 * boxes in one place take physics half a minute a step. So the guard knows
 * what's being set up, and of what it is a copy, and lets no copy do that.
 */
export class SpawnGuard {
	constructor(game) {
		this.game = game;
		/** Entity -> the ids it was copied from: its own source's, and those of the copies that made it as they were set up. */
		this._lines = new WeakMap();
		this._now = null;
		this._open = new Set();
		this._told = new Set();
	}

	/** Run a hook that sets `entity` up. Until it has ended, whatever it makes is known to be its work. */
	during(entity, hook) {
		const { steps, frame } = this.game.time;
		const turn = { entity, steps, frame };
		const end = () => this._open.delete(turn);
		const before = this._now;
		this._now = entity;
		this._open.add(turn);
		let result;
		try {
			result = hook();
		} finally {
			this._now = before;
			if (typeof result?.then === 'function') result.then(end, end);
			else end();
		}
		return result;
	}

	/** Whether there is room for `count` more entities. If not, says so, once a game. */
	hasRoom(count, what) {
		if (this.game.entities.size + count <= MAX_ENTITIES) return true;
		this._tell('full', `${what} was not made: the game has ${this.game.entities.size} entities, and ${MAX_ENTITIES} is the most it can have. Destroy those that are done with`);
		return false;
	}

	/** Whether `source` may be copied now as `id`, by whoever asks. Returns the copy's line for `join`, or null after saying why not. */
	admit(source, id) {
		if (this.game.entities.has(id)) {
			this.game.reportError(new Error(`Two entities are called "${id}"`), 'spawn');
			return null;
		}
		const from = source.def.copyOf || source.id;
		const line = this._line();
		if (line.has(from)) {
			this._tell(`line ${from}`, `"${from}" was not copied: a script of its own copy asked for it while that was being set up, and every copy would do the same without end. Let only the original do it: if (this.entity.id === '${from}')`);
			return null;
		}
		return this.hasRoom(1 + entitiesUnder(source).length, `A copy of "${from}"`) ? line.add(from) : null;
	}

	/** Note by whom these were made. `line`: what `admit` gave, or by default that of whoever asks now. */
	join(entities, line = this._line()) {
		if (line.size) for (const entity of entities) this._lines.set(entity, line);
	}

	/** What everybody who may be asking has been copied from. */
	_line() {
		const [first, ...others] = this._askers().map((entity) => this._lines.get(entity) || new Set());
		return new Set([...(first || [])].filter((id) => others.every((line) => line.has(id))));
	}

	/** Whose hook is running; or, as nothing tells who goes on after an `await`, all whose hooks haven't ended since the last step or frame. */
	_askers() {
		if (this._now) return [this._now];
		const { steps, frame } = this.game.time;
		return [...this._open].filter((turn) => turn.steps === steps && turn.frame === frame).map(({ entity }) => entity);
	}

	_tell(key, message) {
		if (this._told.has(key)) return;
		this._told.add(key);
		this.game.reportError(new Error(message), 'spawn');
	}
}
