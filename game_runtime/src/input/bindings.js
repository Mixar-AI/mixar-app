// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * What drives each action. A binding is one source:
 *   { keys: ['KeyW'], scale: 1 }           a key or mouse button ('Mouse0' left, 'Mouse1' middle, 'Mouse2' right)
 *   { gamepadButton: 7, scale: 1 }         a button or analogue trigger of a standard gamepad
 *   { gamepadAxis: 0, scale: -1 }          a stick axis (0 left x, 1 left y, 2 right x, 3 right y; down and right are +1)
 * With `half`, a binding gives only its positive side: one direction of a stick, and nothing for the other.
 * An action has one binding or a list; its value is their sum, held to -1..1.
 */
export const DEFAULT_BINDINGS = {
	throttle: [{ keys: ['KeyW', 'ArrowUp'] }, { gamepadButton: 7 }],
	brake: [{ keys: ['KeyS', 'ArrowDown'] }, { gamepadButton: 6 }],
	// Left is positive.
	steer: [{ keys: ['KeyA', 'ArrowLeft'] }, { keys: ['KeyD', 'ArrowRight'], scale: -1 }, { gamepadAxis: 0, scale: -1 }],
	move_x: [{ keys: ['KeyD', 'ArrowRight'] }, { keys: ['KeyA', 'ArrowLeft'], scale: -1 }, { gamepadAxis: 0 }],
	move_y: [{ keys: ['KeyW', 'ArrowUp'] }, { keys: ['KeyS', 'ArrowDown'], scale: -1 }, { gamepadAxis: 1, scale: -1 }],
	// The mouse adds to these two (see InputSystem.addLook).
	look_x: [{ gamepadAxis: 2 }],
	look_y: [{ gamepadAxis: 3, scale: -1 }],
	handbrake: [{ keys: ['Space'], gamepadButton: 0 }],
	jump: [{ keys: ['Space'], gamepadButton: 0 }],
	run: [{ keys: ['ShiftLeft', 'ShiftRight'], gamepadButton: [10, 4] }],
	interact: [{ keys: ['KeyE'], gamepadButton: 2 }],
	fire: [{ keys: ['KeyJ', 'Mouse0'], gamepadButton: 5 }],
	reset: [{ keys: ['KeyR'], gamepadButton: 8 }],
	camera: [{ keys: ['KeyC'], gamepadButton: 3 }],
	pause: [{ keys: ['Escape', 'KeyP'], gamepadButton: 9 }],
	// A gamepad in the menus. The keyboard reaches them through the page's own focus.
	menu_ok: [{ gamepadButton: 0 }],
	menu_back: [{ gamepadButton: 1 }],
	menu_up: [{ gamepadButton: 12 }, { gamepadAxis: 1, scale: -1, half: true }],
	menu_down: [{ gamepadButton: 13 }, { gamepadAxis: 1, half: true }],
	menu_left: [{ gamepadButton: 14 }, { gamepadAxis: 0, scale: -1, half: true }],
	menu_right: [{ gamepadButton: 15 }, { gamepadAxis: 0, half: true }],
};

const list = (value) => (value === undefined || value === null ? [] : Array.isArray(value) ? value : [value]);

/** One or many bindings as written in a manifest or a script -> the list the input system reads. */
export function normaliseBindings(spec) {
	const bindings = [];
	for (const item of list(spec)) {
		// A bare string is a key: "KeyF".
		const from = typeof item === 'string' ? { keys: [item] } : item;
		if (!from || typeof from !== 'object') continue;
		const scale = Number(from.scale ?? 1);
		bindings.push({
			keys: list(from.keys ?? from.key).map(String),
			buttons: list(from.gamepadButton).map(Number).filter(Number.isInteger),
			axes: list(from.gamepadAxis).map(Number).filter(Number.isInteger),
			scale: Number.isFinite(scale) ? scale : 1,
			half: from.half === true,
		});
	}
	return bindings;
}

/** A stick's rest position is never quite 0: nothing below `zone`, then a full range from there. */
export function deadZone(value, zone = 0.15) {
	const size = Math.abs(value);
	if (size <= zone) return 0;
	return Math.sign(value) * Math.min(1, (size - zone) / (1 - zone));
}

const clamp = (value) => Math.min(1, Math.max(-1, value));

/**
 * An action's value from the devices. `keys`: has(code) -> bool. `pad`: { buttons: [{ value }], axes: [] } or null.
 * Two keys of one binding are one press; opposite bindings cancel out.
 */
export function readBindings(bindings, keys, pad) {
	let value = 0;
	for (const binding of bindings) {
		let part = binding.keys.some((code) => keys.has(code)) ? 1 : 0;
		if (pad) {
			for (const index of binding.buttons) part = Math.max(part, deadZone(pad.buttons[index]?.value ?? 0, 0.05));
			for (const index of binding.axes) {
				const axis = deadZone(pad.axes[index] ?? 0);
				if (Math.abs(axis) > Math.abs(part)) part = axis;
			}
		}
		part *= binding.scale;
		value += binding.half ? Math.max(0, part) : part;
	}
	return clamp(value);
}
