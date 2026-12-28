// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/** How fast a stick held right over moves the pointer: half view heights a second. */
export const STICK_RATE = 1.8;

const hold = (value) => Math.min(1, Math.max(-1, Number(value) || 0));

/**
 * Where the player points, in the view's own terms: x right, y up, -1..1 from
 * edge to edge and (0, 0) the middle, whatever the size of the page. The mouse,
 * the last finger and a stick share the one place; code may put it elsewhere
 * for as long as it likes, and the devices' place is kept meanwhile.
 */
export class Pointer {
	constructor() {
		this.x = 0;
		this.y = 0;
		/** False until something has pointed at the view. */
		this.inside = false;
		/** What moved it last: 'mouse', 'touch', 'stick', or null. */
		this.by = null;
		/** `{ x, y }` while code has it. */
		this.own = null;
	}

	/** `captured`: the mouse has no place on the page while the view has it, so it is in the middle. */
	read(captured = false) {
		if (this.own) return { ...this.own, inside: true };
		if (captured) return { x: 0, y: 0, inside: true };
		return { x: this.x, y: this.y, inside: this.inside };
	}

	/** Code's own place, or null to give it back to the devices. */
	set(x, y) {
		this.own = x === null || x === undefined ? null : { x: hold(x), y: hold(y) };
	}

	/** Put it where an event is. `box`: the view's rectangle on the page. Off the view it waits at the edge it left by. */
	moveTo(clientX, clientY, box, by) {
		if (!(box.width > 0 && box.height > 0)) return;
		const x = ((clientX - box.left) / box.width) * 2 - 1;
		const y = 1 - ((clientY - box.top) / box.height) * 2;
		if (!this.inside && (Math.abs(x) > 1 || Math.abs(y) > 1)) return;
		this._put(x, y, by);
	}

	/** Push it along with a stick, finer near the stick's middle, and as fast across as up. */
	push(x, y, dt, aspect = 1) {
		const step = STICK_RATE * dt;
		this._put(this.x + (x * Math.abs(x) * step) / aspect, this.y + y * Math.abs(y) * step, 'stick');
	}

	_put(x, y, by) {
		this.x = hold(x);
		this.y = hold(y);
		this.inside = true;
		this.by = by;
	}
}
