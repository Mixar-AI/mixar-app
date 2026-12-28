// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Works out, from a model somebody made with no thought for physics, what a Car needs: where its wheels are, how big it is,
// and which way it faces. The idea is measureCar's, in Patch's "Realistic car" block (MIT, see third_party/patch-car/).

import * as THREE from 'three/webgpu';

import { frameInverse, worldPose } from '../physics/frames.js';
import { boundsOf, ownMeshes } from '../physics/geometry.js';
import { coverName, fileName, innerName, wheelName } from './names.js';

const AXES = { '+x': [1, 0, 0], '-x': [-1, 0, 0], '+y': [0, 1, 0], '-y': [0, -1, 0], '+z': [0, 0, 1], '-z': [0, 0, -1] };
const REST = 'mixarWheelRest';
const average = (list, key) => list.reduce((sum, item) => sum + item.centre[key], 0) / list.length;

/** The axis of the frame that `v` runs along most, as a unit vector. */
function snap(v) {
	const best = ['x', 'y', 'z'].reduce((a, b) => (Math.abs(v[b]) > Math.abs(v[a]) ? b : a));
	const out = new THREE.Vector3();
	out[best] = Math.sign(v[best]) || 1;
	return out;
}

/**
 * Fit a car to an entity's object.
 *
 * Returns the car in its own frame (origin on the ground under its middle, +z ahead, +x to its left, metres):
 * - `wheels`: four of `{ key, x, y, z, radius, front }`, what the physics stands on;
 * - `size`: `{ width, height, length }` of the whole car, its height from the ground its wheels stand on to its top;
 * - `parts`: the wheel nodes to move, each `{ node, wheel: index, centre: Vector3 }`;
 * - `offset`: the object's pose in the car's frame, `{ position, quaternion }`;
 * - `forward`: the axis of the object it drives along, "+z" and so on;
 * - `warnings`: what it had to guess.
 */
export function fitCar(entity, props) {
	const object = entity.object3d;
	const warnings = [];
	const position = new THREE.Vector3();
	const turned = new THREE.Quaternion();
	worldPose(object, position, turned);

	const own = frameInverse(position, turned);
	let found = props.wheel_data ? [] : findWheels(entity, props, own, warnings);
	for (const wheel of found) wheel.centre = boundsOf(wheel.meshes, own).getCenter(new THREE.Vector3());

	// The car's axes in the object's: up is whichever axis points most at the sky, ahead is `forward`.
	const up = snap(new THREE.Vector3(0, 1, 0).applyQuaternion(turned.clone().invert()));
	let ahead = axisOf(props.forward, up, warnings, entity);
	if (props.wheel_data) found = readWheelData(props.wheel_data, ahead);
	const named = aheadFromNames(found, up);
	if (named && named.dot(ahead) < 0.5) {
		warnings.push(`"${entity.id}": its front wheels are at its ${label(named)} end, not at "forward" ${label(ahead)}, so it drives ${label(named)}`);
		ahead = named;
	}
	const left = new THREE.Vector3().crossVectors(up, ahead);
	const axes = new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(left, up, ahead));

	// Measure again along the car's own axes, so a car parked at an angle is no wider than it is.
	const inverse = frameInverse(position, turned.clone().multiply(axes));
	for (const wheel of found) {
		if (!wheel.meshes) {
			wheel.centre.applyQuaternion(axes.clone().invert());
			continue;
		}
		const box = boundsOf(wheel.meshes, inverse);
		box.getCenter(wheel.centre);
		wheel.radius = (box.max.y - box.min.y) / 2;
		wheel.width = box.max.x - box.min.x;
	}
	addCovers(entity, found, inverse);
	const wheelMeshes = new Set(found.flatMap((wheel) => (wheel.nodes || []).flatMap(meshesUnder)));
	const body = boundsOf(ownMeshes(entity).filter((mesh) => !wheelMeshes.has(mesh)), inverse);
	const corners = found.length >= 2 ? cornersOf(found, body) : null;
	const wheels = corners || guessWheels(body, props.size, entity, warnings);

	// The car's own origin: on the ground, between its wheels, half-way along its body, which may reach further out at one end.
	const ground = Math.min(...wheels.map((w) => w.y - w.radius));
	const middle = (wheels[0].x + wheels[1].x + wheels[2].x + wheels[3].x) / 4;
	const size = sizeOf(props.size, body, wheels, found, ground);
	const along = body ? (body.min.z + body.max.z) / 2 : (wheels[0].z + wheels[2].z) / 2;
	const origin = new THREE.Vector3(middle, ground, along);
	for (const w of wheels) {
		w.x -= origin.x;
		w.y -= origin.y;
		w.z -= origin.z;
	}
	const quaternion = axes.clone().invert();
	return {
		wheels,
		size,
		parts: found.filter((wheel) => wheel.corner >= 0).flatMap((wheel) => (wheel.nodes || []).map((node) => ({ node, wheel: wheel.corner, centre: wheel.centre.clone().sub(origin) }))),
		offset: { position: origin.negate(), quaternion },
		forward: label(ahead),
		warnings,
	};
}

const label = (axis) => Object.keys(AXES).find((key) => new THREE.Vector3(...AXES[key]).dot(axis) > 0.9) || 'other';

function axisOf(forward, up, warnings, entity) {
	const text = String(forward || '+z').toLowerCase().trim();
	const axis = AXES[text.length === 1 ? `+${text}` : text];
	const ahead = Array.isArray(forward) ? snap(new THREE.Vector3(...forward)) : new THREE.Vector3(...(axis || AXES['+z']));
	if (!axis && !Array.isArray(forward)) warnings.push(`"${entity.id}": "forward" is ${JSON.stringify(forward)}, not an axis such as "+z" or "-x"`);
	if (Math.abs(ahead.dot(up)) < 0.5) return ahead;
	const other = Math.abs(up.z) > 0.5 ? new THREE.Vector3(0, up.z > 0 ? -1 : 1, 0) : new THREE.Vector3(0, 0, 1);
	warnings.push(`"${entity.id}": "forward" ${label(ahead)} points up or down in this model, so it drives ${label(other)}`);
	return other;
}

/** The wheel nodes: the ones named in `wheels`, else every node under the entity with a wheel's name. */
function findWheels(entity, props, own, warnings) {
	const root = entity.object3d;
	const found = [];
	const take = (node, name, inner = false) => {
		putBack(node);
		found.push({ nodes: [node], name, inner });
	};
	if (props.wheels) {
		const nodes = entity.game.platform.nodes;
		for (const [key, wanted] of Object.entries(props.wheels)) {
			if (!wanted) continue;
			let node = null;
			root.traverse((o) => {
				if (!node && (fileName(o) === wanted || o.name === wanted)) node = o;
			});
			if (!node && nodes && nodes.get(wanted)) root.attach((node = nodes.get(wanted))); // Beside the car, not under it
			if (node) take(node, key);
			else warnings.push(`"${entity.id}": there is no wheel called "${wanted}"`);
		}
	}
	if (found.length < 2) {
		found.length = 0;
		root.updateWorldMatrix(true, true);
		const walk = (object) => {
			const name = fileName(object);
			const is = object !== root && wheelName(name);
			const before = found.length;
			// The deepest wheel wins over a group of them. What holds one wheel's own parts wins over those: a corner's group
			// ("wheel_fl" with a tyre and a rim), and a tyre with its rim under it.
			if (!is || !is.corner) for (const child of object.children) walk(child);
			// "Steering_FL" may hold a road wheel, with its rim. Rims and hubs with no wheel round them are the steering wheel's.
			if (object !== root && /steer/i.test(name) && found.slice(before).every(({ inner }) => inner)) found.length = before;
			if (!is) return;
			if (found.length > before) {
				if (!isOneWheel(object, found.slice(before), own)) return;
				found.length = before;
				take(object, null, innerName(name));
				return;
			}
			const parts = is.corner || object.isMesh ? [] : object.children.filter((child) => !coverName(fileName(child)));
			if (parts.length > 1) for (const child of parts) take(child, null, innerName(name));
			else take(object, is.corner, innerName(name));
		};
		walk(root);
	}
	root.updateWorldMatrix(true, true);
	for (const wheel of found) wheel.meshes = meshesUnder(wheel.nodes[0]);
	return found.filter((wheel) => wheel.meshes.length && boundsOf(wheel.meshes, new THREE.Matrix4()));
}

/** In a copy of a car that was already driving, put a wheel back where the model had it. */
function putBack(node) {
	if (!node.userData[REST]) return;
	node.matrix.fromArray(node.userData[REST]);
	node.matrix.decompose(node.position, node.quaternion, node.scale);
	node.updateWorldMatrix(true, true);
}

/** Let the covers that are nodes of their own go round with the wheel whose axle they sit on. One over a tyre, like a mudguard, stays. */
function addCovers(entity, found, frame) {
	const wheels = found.filter((wheel) => wheel.meshes);
	const taken = new Set(wheels.map((wheel) => wheel.nodes[0]));
	const walk = (object) => {
		if (taken.has(object)) return true; // What's under a wheel goes round already
		const holdsWheel = object.children.map(walk).some(Boolean);
		const meshes = !holdsWheel && coverName(fileName(object)) ? meshesUnder(object) : [];
		if (!meshes.length) return holdsWheel;
		putBack(object);
		const at = boundsOf(meshes, frame).getCenter(new THREE.Vector3());
		const on = wheels.find(({ centre, radius }) => Math.hypot(at.y - centre.y, at.z - centre.z) < radius * 0.15 && Math.abs(at.x - centre.x) < radius);
		if (on) on.nodes.push(object);
		return !!on;
	};
	if (wheels.length) walk(entity.object3d);
}

const meshesUnder = (node) => {
	const meshes = [];
	node.traverse((o) => o.isMesh && o.geometry.attributes.position && meshes.push(o));
	return meshes;
};

/** Are the wheels found under a node all parts of one, itself? They are when they share its middle; four on a frame do not. */
function isOneWheel(node, inside, own) {
	const whole = boundsOf(meshesUnder(node), own);
	if (!whole) return false;
	const radius = whole.getSize(new THREE.Vector3()).toArray().sort((a, b) => b - a)[1] / 2; // A wheel's two longer sides are alike
	const middle = whole.getCenter(new THREE.Vector3());
	return inside.every(({ nodes }) => {
		const part = boundsOf(meshesUnder(nodes[0]), own);
		return !part || part.getCenter(new THREE.Vector3()).distanceTo(middle) < radius / 2;
	});
}

/** `wheel_data` as wheels in the object's own axes. Also takes data already in the car's axes (front at +z) for a model that faces another way. */
function readWheelData(data, ahead) {
	const wheels = data.map((w) => ({ centre: new THREE.Vector3(w.x, w.y, w.z), radius: w.radius, front: !!w.front, name: w.front ? 'f' : 'r' }));
	const front = wheels.filter((w) => w.front);
	const rear = wheels.filter((w) => !w.front);
	if (front.length && rear.length && ahead.z < 0.5 && average(front, 'z') - average(rear, 'z') > Math.abs(average(front, 'x') - average(rear, 'x')) * 2) {
		const axes = new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(new THREE.Vector3(0, 1, 0).cross(ahead), new THREE.Vector3(0, 1, 0), ahead));
		for (const w of wheels) w.centre.applyQuaternion(axes);
	}
	return wheels;
}

/** Where the front is, if the wheels' names say. */
function aheadFromNames(found, up) {
	const front = found.filter((w) => w.name && w.name[0] === 'f');
	const rear = found.filter((w) => w.name && w.name[0] === 'r');
	if (!front.length || !rear.length) return null;
	const run = new THREE.Vector3(average(front, 'x') - average(rear, 'x'), average(front, 'y') - average(rear, 'y'), average(front, 'z') - average(rear, 'z'));
	run.addScaledVector(up, -run.dot(up));
	return run.length() > 1e-3 ? snap(run) : null;
}

/**
 * Four wheels for the physics from however many the model has: a tyre and its rim are one, a truck's rear axles become one
 * between them, and a side with no wheel (a bike, a three-wheeler) mirrors the other. Gives each found wheel its `corner`.
 */
function cornersOf(found, body) {
	const largest = Math.max(...found.map((w) => w.radius));
	const lowest = Math.min(...found.map((w) => w.centre.y - w.radius));
	// Not a hub or a cap, which goes round with the wheel it's in, nor the spare on the back.
	const rolling = found.filter((w) => w.radius > largest * 0.55 && w.centre.y - w.radius < lowest + largest * 0.6);
	const front = Math.max(...rolling.map((w) => w.centre.z));
	const rear = Math.min(...rolling.map((w) => w.centre.z));
	if (!(front - rear > largest)) return null; // One axle, or wheels in a heap
	const xs = rolling.map((w) => w.centre.x);
	const middle = (Math.min(...xs) + Math.max(...xs)) / 2;
	const reach = Math.max((Math.max(...xs) - Math.min(...xs)) / 2, body ? (body.max.x - body.min.x) * 0.3 : 0, largest * 0.6);
	const corners = [];
	for (const end of ['f', 'r']) {
		const axle = rolling.filter((w) => w.centre.z > (front + rear) / 2 === (end === 'f'));
		for (const side of [1, -1]) {
			const here = axle.filter((w) => (w.centre.x - middle) * side > largest * 0.15);
			const from = here.length ? here : axle;
			const radius = Math.max(...from.map((w) => w.radius));
			corners.push({
				key: end + (side > 0 ? 'l' : 'r'), front: end === 'f', radius,
				x: here.length ? average(here, 'x') : middle + side * reach, y: average(from.filter((w) => w.radius > radius * 0.9), 'y'), z: average(from, 'z'),
			});
		}
	}
	for (const w of found) {
		if (!rolling.includes(w) && !rolling.some((other) => other.centre.distanceTo(w.centre) < other.radius * 0.6)) continue;
		const away = (c) => Math.abs(c.z - w.centre.z) * 2 + Math.abs(c.x - w.centre.x);
		w.corner = corners.reduce((best, c, i) => (away(c) < away(corners[best]) ? i : best), 0);
	}
	return corners;
}

/** Nothing to measure: put wheels where a car this size would have them. */
function guessWheels(body, asked, entity, warnings) {
	warnings.push(`"${entity.id}": no wheels found by name and no "wheel_data", so their places are guessed from its size and none of them turn`);
	const box = body || new THREE.Box3(new THREE.Vector3(-0.9, 0, -2.1), new THREE.Vector3(0.9, 1.4, 2.1));
	const width = asked ? asked.width : box.max.x - box.min.x;
	const length = asked ? asked.length : box.max.z - box.min.z;
	const height = asked ? asked.height : box.max.y - box.min.y;
	const radius = Math.min(length * 0.08, height * 0.25);
	const middle = box.getCenter(new THREE.Vector3());
	return ['fl', 'fr', 'rl', 'rr'].map((key) => ({
		key, front: key[0] === 'f', radius,
		x: middle.x + (key[1] === 'l' ? 1 : -1) * width * 0.4, y: box.min.y + radius, z: middle.z + (key[0] === 'f' ? 1 : -1) * length * 0.3,
	}));
}

/** What `size` says, and what it doesn't say measured. */
function sizeOf(asked, body, wheels, found, ground) {
	const { width, height, length } = asked || {};
	const measured = measure(body, wheels, found, ground);
	return { width: width || measured.width, height: height || measured.height, length: length || measured.length };
}

function measure(body, wheels, found, ground) {
	const track = Math.abs(wheels[0].x - wheels[1].x);
	const wheelbase = Math.abs(wheels[0].z - wheels[2].z);
	const { radius } = wheels[0];
	if (!body) return { width: track * 1.2, height: radius * 4, length: wheelbase * 1.55 };
	// Mirrors and wings count in the bounds but shouldn't hit anything.
	const tyre = Math.max(0, ...found.map((w) => w.width || 0));
	const width = body.max.x - body.min.x;
	return {
		width: tyre ? Math.min(width, (track + tyre) * 1.15) : width,
		height: Math.max(body.max.y - ground, radius * 2),
		length: Math.max(body.max.z - body.min.z, wheelbase),
	};
}

export { REST };
