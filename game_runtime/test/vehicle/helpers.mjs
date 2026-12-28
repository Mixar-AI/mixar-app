// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { install as installPhysics } from '../../src/physics/index.js';
import { install as installVehicle } from '../../src/vehicle/index.js';
import { GROUND, play } from '../physics/helpers.mjs';

export const STEP = 1 / 120;
export const DIRECTIONS = { '+z': [0, 0, 1], '-z': [0, 0, -1], '+x': [1, 0, 0], '-x': [-1, 0, 0] };
const material = () => new THREE.MeshStandardMaterial();

/**
 * A car as somebody might model it: a body, four wheels, its nose along `forward`, its origin wherever `origin` says (in
 * the car's own axes: left, up, ahead). `wheels: false` makes it all one piece.
 */
export function model({ forward = '+z', names = ['part_wheel_fl', 'part_wheel_fr', 'part_wheel_rl', 'part_wheel_rr'], wheels = true, width = 1.8, height = 1.4, length = 4.2, radius = 0.33, origin = [0, 0, 0], wheelbase = 0.6 } = {}) {
	const inner = new THREE.Group();
	const add = (geometry, name, x, y, z) => {
		const mesh = new THREE.Mesh(geometry, material());
		mesh.name = name;
		mesh.position.set(x - origin[0], y - origin[1], z - origin[2]);
		inner.add(mesh);
		return mesh;
	};
	add(new THREE.BoxGeometry(width, height - radius * 0.6, length), 'Body', 0, (height + radius * 0.6) / 2, 0);
	const tyre = new THREE.CylinderGeometry(radius, radius, 0.22, 20).rotateZ(Math.PI / 2);
	const track = width * 0.43;
	[[1, 1], [-1, 1], [1, -1], [-1, -1]].forEach(([side, end], i) => add(tyre, wheels ? names[i] : `Piece${i}`, side * track, radius, (end * length * wheelbase) / 2));
	const ahead = new THREE.Vector3(...DIRECTIONS[forward]);
	const up = new THREE.Vector3(0, 1, 0);
	const turn = new THREE.Matrix4().makeBasis(up.clone().cross(ahead), up, ahead);
	// The nose is baked into where the parts are, as an export has it: the car's own node isn't turned.
	const root = new THREE.Group();
	root.name = 'Car';
	for (const child of [...inner.children]) {
		child.updateMatrix();
		child.applyMatrix4(turn);
		root.add(child);
	}
	return root;
}

/** A game with a car in it, on flat ground unless told otherwise, settled for `settle` seconds. */
export async function drive(props = {}, { car = model(), ground = GROUND, settle = 1.5, more = [], ...options } = {}) {
	const nodes = new Map([['Car', car], ...(options.nodes || [])]);
	const game = await play([ground, ...more, { id: 'Car', node: 'Car', tags: ['player'], components: { vehicle: props } }].filter(Boolean), { ...options, installs: [installPhysics, installVehicle], nodes });
	if (game.errors.length) throw new Error(JSON.stringify(game.errors));
	const vehicle = game.find('Car').get('vehicle');
	game.step(Math.round(settle / STEP));
	return { game, vehicle, entity: game.find('Car'), car: vehicle.car };
}

/** Hold the controls for `seconds`. `each(t)` may return false to stop early. Returns the seconds it ran. */
export function run(game, seconds, controls, each = null) {
	const steps = Math.round(seconds / STEP);
	for (let i = 0; i < steps; i++) {
		const now = typeof controls === 'function' ? controls(i * STEP) : controls;
		for (const name of ['throttle', 'brake', 'steer', 'handbrake', 'reset']) game.input.setVirtual(name, now[name] ?? 0);
		game.step(1);
		if (each && each((i + 1) * STEP) === false) return (i + 1) * STEP;
	}
	return seconds;
}

export const kmh = (vehicle) => vehicle.speed * 3.6;
/** The way the model's own nose points in the world. */
export const nose = (entity, forward = '+z') => new THREE.Vector3(...DIRECTIONS[forward]).applyQuaternion(entity.quaternion);
