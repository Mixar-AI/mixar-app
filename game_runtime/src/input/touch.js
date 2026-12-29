// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { applyTheme, el, icon, styleSheet } from '../ui/dom.js';

const ICONS = {
	left: 'M15.5 4.5 7 12l8.5 7.5z',
	right: 'M8.5 4.5 17 12l-8.5 7.5z',
	throttle: 'M12 5 4.5 13h4.8v6h5.4v-6h4.8z',
	brake: 'M5 5h14v4H5zm0 10h14v4H5z',
	handbrake: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm-1.2 4h2.4v6.4h-2.4zm0 8h2.4v2.3h-2.4z',
	jump: 'M12 4 4 13.5h5V20h6v-6.5h5z',
	fire: 'M12 2.5a9.5 9.5 0 1 0 0 19 9.5 9.5 0 0 0 0-19zm0 5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9z',
	interact: 'M11 3h2v9h5l-6 8-6-8h5z',
	reset: 'M12 5V1.5L6.5 6 12 10.5V7.5a5 5 0 1 1-5 5H4.5A7.5 7.5 0 1 0 12 5z',
	camera: 'M4 7h4l1.5-2.5h5L16 7h4v12H4zm8 2.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z',
	pause: 'M6 4h4.5v16H6zm7.5 0H18v16h-4.5z',
};

const CSS = `
.mx-touch { position: absolute; inset: 0; z-index: 4; pointer-events: none; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none;
	padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left); }
.mx-touch[hidden] { display: none; }
.mx-touch * { box-sizing: border-box; }
.mx-pad { position: absolute; display: grid; place-items: center; border: 0; padding: 0; color: #fff; pointer-events: auto; touch-action: none;
	background: rgb(0 0 0 / .34); border-radius: 50%; }
.mx-pad .mx-icon { width: 44%; height: 44%; fill: currentColor; }
.mx-pad.mx-on { background: var(--mx-accent, #7F9B78); color: var(--mx-on-accent, #000); }
.mx-steer { left: 18px; bottom: 22px; width: min(43%, 236px); height: 108px; border-radius: 54px; grid-template-columns: 1fr 1fr; overflow: hidden; }
.mx-steer span { display: grid; place-items: center; width: 100%; height: 100%; }
.mx-steer .mx-icon { width: 42px; height: 42px; }
.mx-steer.mx-on { background: rgb(0 0 0 / .34); color: #fff; }
.mx-steer span.mx-on { background: var(--mx-accent, #7F9B78); color: var(--mx-on-accent, #000); }
.mx-throttle { right: 18px; bottom: 22px; width: min(23%, 104px); height: 132px; border-radius: 30px; }
.mx-brake { right: calc(min(23%, 104px) + 30px); bottom: 22px; width: min(18%, 82px); height: 92px; border-radius: 26px; }
.mx-stick { left: 22px; bottom: 26px; width: 136px; height: 136px; }
.mx-stick.mx-on { background: rgb(0 0 0 / .42); }
.mx-knob { width: 58px; height: 58px; border-radius: 50%; background: #fff; opacity: .9; }
.mx-small { width: 58px; height: 58px; }
.mx-big { right: 22px; bottom: 34px; width: 92px; height: 92px; }
.mx-corner { width: 44px; height: 44px; top: 14px; }
`;

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

/** Where a finger on the steering pad steers: left positive, full lock well before the edge, nothing right at the middle. */
export function steerAt(x, width) {
	const off = (x / width) * 2 - 1;
	return Math.abs(off) < 0.08 ? 0 : clamp(-off * 2.2, -1, 1);
}

/** A thumb `dx`, `dy` pixels from the stick's middle (down positive) -> the move axes. Pushed right out is a run. */
export function stickAt(dx, dy, radius) {
	const length = Math.hypot(dx, dy);
	const size = clamp((length / radius - 0.12) / 0.88, 0, 1);
	if (size === 0) return { x: 0, y: 0, run: 0 };
	return { x: (dx / length) * size, y: (-dy / length) * size, run: size > 0.92 ? 1 : 0 };
}

/** Which controls a game needs: `{ layout: 'vehicle' | 'stick' | 'none', buttons: [actions] }`. */
export function touchLayout(game) {
	const wanted = game.manifest.input && game.manifest.input.touch;
	if (wanted === false) return { layout: 'none', buttons: [] };
	const player = game.player;
	const layout = (wanted && wanted.layout) || (player ? (player.has('vehicle') ? 'vehicle' : 'stick') : 'none');
	const buttons = (wanted && wanted.buttons) || (layout === 'vehicle' ? ['handbrake'] : layout === 'stick' ? ['jump'] : []);
	return { layout, buttons };
}

/**
 * The on-screen controls: steering and pedals for a vehicle, a stick and
 * buttons for anything on foot. Made only once a finger is the likely way to
 * play, and shown only during play.
 */
export class TouchControls {
	constructor(input) {
		this.input = input;
		this.game = input.game;
		this.root = null;
		this.pads = false; // whether anything of it lies where the thumbs are
		this._letGo = [];
		this._abort = new AbortController();
		const coarse = typeof matchMedia === 'function' && matchMedia('(hover: none) and (pointer: coarse)').matches;
		if (coarse) this._build();
		else window.addEventListener('pointerdown', (event) => {
			if (event.pointerType === 'touch') this._build();
		}, { signal: this._abort.signal, capture: true });
	}

	update() {
		if (!this.root) return;
		const hidden = this.game.state !== 'playing';
		if (hidden === this.root.hidden) return;
		this.root.hidden = hidden;
		// A hidden pad hears no finger lift.
		if (hidden) for (const letGo of this._letGo) letGo();
	}

	dispose() {
		this._abort.abort();
		if (this.root) this.root.remove();
		this.root = null;
		this.pads = false;
	}

	_build() {
		const container = this.game.platform.container;
		if (this.root || !container) return;
		const root = (this.root = el('div', 'mx-touch'));
		root.append(styleSheet(CSS));
		applyTheme(root, this.game.manifest.theme);
		const { layout, buttons } = touchLayout(this.game);
		this.pads = layout !== 'none' || buttons.length > 0;
		if (layout === 'vehicle') {
			this._steering();
			this._button('throttle', 'mx-throttle');
			this._button('brake', 'mx-brake');
		} else if (layout === 'stick') this._stick();

		// Extra buttons go up from the pedals, or round the big one.
		const spots = layout === 'vehicle' ? [[22, 172], [92, 172], [22, 244]] : [[128, 40], [104, 122], [28, 144], [178, 100]];
		buttons.forEach((name, index) => {
			if (index === 0 && layout === 'stick') return this._button(name, 'mx-big');
			const [right, bottom] = spots[(layout === 'stick' ? index - 1 : index) % spots.length];
			const pad = this._button(name, 'mx-small');
			pad.style.right = `${right}px`;
			pad.style.bottom = `${bottom}px`;
			return pad;
		});
		// No keyboard: the two things that would otherwise be out of reach.
		this._button('pause', 'mx-corner').style.right = '14px';
		if (layout !== 'none') this._button('reset', 'mx-corner').style.right = '68px';
		container.append(root);
		this.update();
	}

	_pad(className, label, move, end) {
		const pad = el('div', `mx-pad ${className}`);
		pad.setAttribute('role', 'button');
		pad.setAttribute('aria-label', label);
		const { signal } = this._abort;
		let finger = null;
		const letGo = () => {
			if (finger === null) return;
			finger = null;
			pad.classList.remove('mx-on');
			end();
		};
		this._letGo.push(letGo);
		pad.addEventListener('pointerdown', (event) => {
			event.preventDefault();
			if (finger !== null) return;
			finger = event.pointerId;
			try {
				pad.setPointerCapture(finger);
			} catch {
				// The finger has already gone.
			}
			pad.classList.add('mx-on');
			move(event, pad.getBoundingClientRect());
		}, { signal });
		pad.addEventListener('pointermove', (event) => {
			if (event.pointerId === finger) move(event, pad.getBoundingClientRect());
		}, { signal });
		for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) pad.addEventListener(name, (event) => {
			if (event.pointerId === finger) letGo();
		}, { signal });
		this.root.append(pad);
		return pad;
	}

	_button(name, className) {
		const { touch } = this.input;
		const pad = this._pad(className, name.replaceAll('_', ' '), () => touch.set(name, 1), () => touch.delete(name));
		if (ICONS[name]) pad.append(icon(ICONS[name]));
		else pad.append(el('span', '', name.slice(0, 1).toUpperCase()));
		return pad;
	}

	_steering() {
		const { touch } = this.input;
		const halves = [el('span'), el('span')];
		const show = (value) => {
			halves[0].classList.toggle('mx-on', value > 0);
			halves[1].classList.toggle('mx-on', value < 0);
			touch.set('steer', value);
		};
		const pad = this._pad('mx-steer', 'steer', (event, box) => show(steerAt(event.clientX - box.left, box.width)), () => {
			show(0);
			touch.delete('steer');
		});
		halves[0].append(icon(ICONS.left));
		halves[1].append(icon(ICONS.right));
		pad.append(...halves);
	}

	_stick() {
		const { touch } = this.input;
		const knob = el('span', 'mx-knob');
		const set = (dx, dy, radius) => {
			const { x, y, run } = stickAt(dx, dy, radius);
			touch.set('move_x', x);
			touch.set('move_y', y);
			touch.set('run', run);
			const reach = Math.min(1, radius / Math.max(Math.hypot(dx, dy), 1));
			knob.style.transform = `translate(${dx * reach}px, ${dy * reach}px)`;
		};
		const pad = this._pad('mx-stick', 'move', (event, box) => {
			set(event.clientX - box.left - box.width / 2, event.clientY - box.top - box.height / 2, box.width * 0.42);
		}, () => {
			knob.style.transform = '';
			for (const name of ['move_x', 'move_y', 'run']) touch.delete(name);
		});
		pad.append(knob);
	}
}
