// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

const SHORTEST_LAP = 3;

/**
 * How far round the course the player is. `indices` are the checkpoints'
 * numbers, in any order and with any gaps; the lowest is the start and finish
 * line. The first time over that line only starts the lap, so a grid behind
 * it, on it or just past it all work. A lap is every checkpoint in order and
 * then the line again. With `toGoal` the course runs from A to B: a goal ends
 * it, so no checkpoint makes a lap or a finish. Knows nothing of the game: `clock` is seconds since "go".
 */
export class Course {
	constructor(indices, laps = 3, toGoal = false) {
		this.order = [...new Set(indices)].sort((a, b) => a - b);
		/** 0 is an endless run. */
		this.laps = laps;
		this.toGoal = toGoal;
		this.lap = 1;
		this.last = null;
		this.lapStart = 0;
		this.lapTimes = [];
		this.best = 0;
		/** Place in `order` of the checkpoint to pass next. */
		this._next = this.order.length > 1 ? 1 : 0;
		this.finished = false;
	}

	/** The number of the checkpoint to head for, or null. */
	get next() {
		if (this.finished || !this.order.length || (this.toGoal && this.complete && this.last !== null)) return null;
		return this.order[this._next];
	}

	/** Every checkpoint of this lap is behind us: only the line (or a goal) is left. */
	get complete() {
		return this._next === 0;
	}

	/**
	 * The player passed checkpoint `index`. Returns what that was: `start` (the
	 * line, before anything else), `checkpoint`, `lap`, `finish`, `again` (the
	 * one passed last), or `wrong` (out of order: it does not count).
	 */
	pass(index, clock) {
		if (this.finished || !this.order.includes(index)) return 'wrong';
		const line = index === this.order[0];
		if (line && this.last === null) {
			this.last = index;
			return 'start';
		}
		// From A to B only the goal is left once every checkpoint is behind: going back over one is neither a lap nor a mistake.
		if (this.toGoal && this.complete) return 'again';
		if (index !== this.next) return index === this.last ? 'again' : 'wrong';
		// On a one-line course, rocking back and forth over the line is not a lap.
		if (this.order.length === 1 && clock - this.lapStart < SHORTEST_LAP) return 'again';
		this.last = index;
		this._next = (this._next + 1) % this.order.length;
		if (!line) return 'checkpoint';
		const time = clock - this.lapStart;
		this.lapStart = clock;
		this.lapTimes.push(time);
		if (this.best === 0 || time < this.best) this.best = time;
		if (this.laps > 0 && this.lapTimes.length >= this.laps) {
			this.finished = true;
			return 'finish';
		}
		this.lap += 1;
		return 'lap';
	}
}
