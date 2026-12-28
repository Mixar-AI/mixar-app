// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

const isTyping = (target) => {
	if (!target || !target.tagName) return false;
	if (target.isContentEditable || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT') return true;
	return target.tagName === 'INPUT' && target.type !== 'range';
};

/** The keyboard, mouse, fingers, pointer lock and gamepads of a browser, feeding an InputSystem. */
export class Devices {
	constructor(input) {
		this.input = input;
		this.game = input.game;
		this.canvas = this.game.platform.canvas || this.game.platform.container || null;
		this.dragging = null;
		/** The finger on the view that went down last: it is the one that points. */
		this._finger = null;
		this._letGo = false;
		this._abort = new AbortController();
		const { signal } = this._abort;

		window.addEventListener('keydown', (event) => this._keyDown(event), { signal });
		window.addEventListener('keyup', (event) => {
			// macOS sends no key-up for keys held together with Cmd.
			if (event.key === 'Meta') input.releaseAll();
			else input.release(event.code);
		}, { signal });
		window.addEventListener('blur', () => this._lostFocus(), { signal });
		document.addEventListener('visibilitychange', () => {
			if (document.hidden) this._lostFocus();
		}, { signal });
		document.addEventListener('pointerlockchange', () => this._lockChanged(), { signal });

		const canvas = this.canvas;
		if (!canvas) return;
		canvas.addEventListener('pointerdown', (event) => this._pointerDown(event), { signal });
		canvas.addEventListener('pointermove', (event) => this._pointerMove(event), { signal });
		// On the window: a mouse over the title or a button is over the view too, and play may begin with no move after it.
		window.addEventListener('pointermove', (event) => {
			if (event.pointerType !== 'touch' || event.pointerId === this._finger) this._point(event);
		}, { signal });
		for (const name of ['pointerup', 'pointercancel']) window.addEventListener(name, (event) => this._pointerUp(event), { signal });
		canvas.addEventListener('contextmenu', (event) => event.preventDefault(), { signal });
		canvas.addEventListener('wheel', (event) => {
			event.preventDefault();
			// Lines and pages, not pixels, in some browsers.
			input.addZoom(event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1));
		}, { signal, passive: false });
	}

	get locked() {
		return !!this.canvas && document.pointerLockElement === this.canvas;
	}

	/** How much wider than high the view is. */
	get aspect() {
		const { clientWidth, clientHeight } = this.canvas || {};
		return clientWidth > 0 && clientHeight > 0 ? clientWidth / clientHeight : 1;
	}

	lock() {
		if (!this.canvas || this.locked || !this.canvas.requestPointerLock) return;
		// Refused with no click behind it, or too soon after Escape: the next click on the game asks again.
		try {
			const asked = this.canvas.requestPointerLock();
			if (asked && asked.catch) asked.catch(() => {});
		} catch {
			// The page is not allowed to: the view turns by dragging.
		}
	}

	unlock() {
		if (!this.locked) return;
		this._letGo = true;
		document.exitPointerLock();
	}

	/** The connected gamepad with a standard layout that was used last, or null. */
	gamepad() {
		if (typeof navigator === 'undefined' || !navigator.getGamepads) return null;
		let best = null;
		let pads;
		try {
			pads = navigator.getGamepads();
		} catch {
			return null; // Not allowed in this frame.
		}
		for (const pad of pads) {
			if (!pad || !pad.connected || pad.mapping !== 'standard') continue;
			if (!best || pad.timestamp > best.timestamp) best = pad;
		}
		return best;
	}

	dispose() {
		this.unlock();
		this._abort.abort();
	}

	_keyDown(event) {
		// The browser's own shortcuts stay the browser's: Cmd+R is not "reset".
		if (event.metaKey || event.altKey) return;
		if (event.ctrlKey && !event.code.startsWith('Control')) return;
		if (isTyping(event.target)) return;
		if (this.game.state === 'playing' && this.input.isBound(event.code)) event.preventDefault();
		if (!event.repeat) this.input.press(event.code);
	}

	_lostFocus() {
		this.dragging = null;
		this.input.releaseAll();
	}

	_lockChanged() {
		if (this.locked) return;
		const ours = this._letGo;
		this._letGo = false;
		this.input.release('Mouse0');
		this.input.release('Mouse2');
		if (!ours && this.input.onPointerLost) this.input.onPointerLost();
	}

	_pointerDown(event) {
		const { input } = this;
		const touch = event.pointerType === 'touch';
		if (touch) this._finger = event.pointerId;
		this._point(event);
		if (!touch) input.press(`Mouse${event.button}`);
		else if (input.aiming) input.tap('fire');
		if (!touch && input.pointerMode === 'lock' && this.game.state === 'playing') {
			this.lock();
			return;
		}
		if (this.dragging) return;
		this.dragging = { id: event.pointerId, x: event.clientX, y: event.clientY };
		try {
			this.canvas.setPointerCapture(event.pointerId);
		} catch {
			// The pointer has already gone.
		}
	}

	_pointerMove(event) {
		if (this.locked) {
			// A browser now and then reports one huge jump just after the lock.
			if (Math.abs(event.movementX) < 500 && Math.abs(event.movementY) < 500) this.input.addLook(event.movementX, event.movementY);
			return;
		}
		const drag = this.dragging;
		if (!drag || drag.id !== event.pointerId || this.input.aiming) return;
		// A finger has less room to move than a mouse.
		const gain = event.pointerType === 'touch' ? 2 : 1;
		this.input.addLook((event.clientX - drag.x) * gain, (event.clientY - drag.y) * gain);
		drag.x = event.clientX;
		drag.y = event.clientY;
	}

	_pointerUp(event) {
		if (event.pointerType !== 'touch') this.input.release(`Mouse${event.button}`);
		if (this.dragging && this.dragging.id === event.pointerId) this.dragging = null;
		if (event.pointerId === this._finger) this._finger = null;
	}

	/** The pointer is where this event is. A captured mouse's events have no place. */
	_point(event) {
		if (this.locked) return;
		this.input.pointerState.moveTo(event.clientX, event.clientY, this.canvas.getBoundingClientRect(), event.pointerType === 'touch' ? 'touch' : 'mouse');
	}
}
