// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { el } from './dom.js';
import { formatDistance } from './format.js';

/** How near the edge a marker may come, as a share of half the screen. */
const EDGE = 0.86;

/**
 * Where to draw a marker for a point given in the camera's own space (-Z ahead).
 * `x` and `y` are -1..1, up positive; off the screen it is held at the edge and
 * `angle` (radians, 0 up, clockwise) points the way to turn.
 */
export function markerAt(point, fov, aspect) {
	const reach = Math.tan(THREE.MathUtils.degToRad(fov) / 2);
	const ahead = -point.z;
	const depth = Math.max(Math.abs(ahead), 0.001);
	let x = point.x / (depth * reach * aspect);
	let y = point.y / (depth * reach);
	if (ahead > 0 && Math.abs(x) <= EDGE && Math.abs(y) <= EDGE) return { x, y, onScreen: true, angle: 0 };
	// Behind us everything is to one side or the other.
	if (ahead <= 0) {
		if (Math.abs(x) < 0.001) x = 0.001;
		x = Math.sign(x) * Math.max(Math.abs(x), EDGE);
		y = Math.min(y, 0);
	}
	const shrink = EDGE / Math.max(Math.abs(x), Math.abs(y), EDGE);
	x *= shrink;
	y *= shrink;
	return { x, y, onScreen: false, angle: Math.atan2(x * aspect, y) };
}

/** The marker over the next checkpoint or the goal, with how far it is. */
export class Waypoint {
	constructor(root) {
		this.node = el('div', 'mx-way');
		this.pointer = el('span', 'mx-way-mark');
		this.text = el('span', 'mx-way-far');
		this.node.append(this.pointer, this.text);
		this.node.hidden = true;
		root.append(this.node);
	}

	/** `target`: an entity or null. */
	update(target, player, camera) {
		if (!target || !player || !camera) {
			this.node.hidden = true;
			return;
		}
		target.object3d.getWorldPosition(place);
		const far = player.object3d.getWorldPosition(spare).distanceTo(place);
		const { x, y, onScreen, angle } = markerAt(place.applyMatrix4(camera.matrixWorldInverse), camera.fov, camera.aspect);
		const { style } = this.node;
		this.node.hidden = false;
		style.left = `${((x + 1) / 2) * 100}%`;
		style.top = `${((1 - y) / 2) * 100}%`;
		// Close by, the thing itself is enough.
		style.opacity = onScreen ? String(Math.min(1, Math.max(0, (far - 6) / 10))) : '1';
		this.node.classList.toggle('mx-off', !onScreen);
		this.pointer.style.transform = onScreen ? '' : `rotate(${angle}rad)`;
		const text = formatDistance(far);
		if (this.text.textContent !== text) this.text.textContent = text;
	}
}

const place = new THREE.Vector3();
const spare = new THREE.Vector3();
