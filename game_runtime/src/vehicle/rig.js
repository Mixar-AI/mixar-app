// SPDX-FileCopyrightText: 2026 Patch
// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { frameInverse, worldPose } from '../physics/frames.js';
import { ownMeshes } from '../physics/geometry.js';
import { fileName } from './names.js';
import { REST } from './fit.js';

const BUMP = 0.45; // How far a wheel is drawn up into its arch, and
const DROOP = 0.6; // how far down out of it, as shares of its radius
const BRAKE_LIGHT = /brake.?light|tail.?light/i;

const move = new THREE.Matrix4();
const step = new THREE.Matrix4();

/**
 * Moves the model's own wheels: up and down with the suspension, steering, and spinning. After CarModel in Patch's
 * "Realistic car" block (MIT, see third_party/patch-car/), but it leaves the model as it was loaded. A wheel turns about
 * its measured middle, wherever its node's origin is, so its node is written as a matrix rather than a position and
 * rotation.
 */
export class WheelRig {
	/** `parts` and `offset` as fitCar gives them; `car` has the wheels they follow. */
	constructor(entity, car, parts, offset) {
		this.car = car;
		this.heights = car.wheels.map(() => 0);
		const position = new THREE.Vector3();
		const quaternion = new THREE.Quaternion();
		worldPose(entity.object3d, position, quaternion);
		// The car's frame, from the object's.
		quaternion.multiply(offset.quaternion.clone().invert());
		position.sub(offset.position.clone().applyQuaternion(quaternion));
		const inverse = frameInverse(position, quaternion);
		this.parts = parts.map(({ node, wheel, centre }) => {
			node.updateWorldMatrix(true, false);
			if (node.matrixAutoUpdate) node.updateMatrix();
			node.userData[REST] = node.matrix.toArray();
			node.matrixAutoUpdate = false;
			const parent = new THREE.Matrix4().multiplyMatrices(inverse, node.parent.matrixWorld);
			return {
				node, wheel, centre,
				before: parent.clone().invert(), // The car's frame -> the parent's
				after: new THREE.Matrix4().makeTranslation(-centre.x, -centre.y, -centre.z).multiply(parent).multiply(node.matrix),
			};
		});
		this.lights = [];
		for (const mesh of ownMeshes(entity)) {
			if (!mesh.material || !mesh.material.emissive || !BRAKE_LIGHT.test(`${mesh.material.name} ${fileName(mesh)}`)) continue;
			mesh.material = mesh.material.clone(); // Another car may share it
			mesh.material.emissive.set('#ff1608');
			mesh.material.emissiveIntensity = 0.15;
			this.lights.push(mesh.material);
		}
	}

	/** Each frame. `alpha` is how far it is between the last two steps, `fixedDt` how long one is. */
	update(dt, alpha, fixedDt) {
		const { car, heights } = this;
		car.wheels.forEach((w, i) => {
			const wanted = Math.min(w.radius * BUMP, Math.max(-w.radius * DROOP, w.ride - w.length));
			heights[i] += (wanted - heights[i]) * Math.min(1, dt * 40);
		});
		for (const { node, wheel, centre, before, after } of this.parts) {
			const w = car.wheels[wheel];
			const angle = (w.angle - w.spin * fixedDt * (1 - alpha)) % (Math.PI * 2);
			move.makeTranslation(centre.x, centre.y + heights[wheel], centre.z);
			if (w.front) move.multiply(step.makeRotationY(w.steerAngle));
			move.multiply(step.makeRotationX(angle));
			node.matrix.multiplyMatrices(before, move).multiply(after);
			node.matrixWorldNeedsUpdate = true;
		}
		if (this.lights.length) {
			const { input, gear } = car;
			const on = gear > 0 ? input.brake > 0 : input.throttle > 0;
			for (const light of this.lights) light.emissiveIntensity += ((on ? 3.5 : 0.15) - light.emissiveIntensity) * Math.min(1, dt * 22);
		}
	}

	/** Leave the model as it came. */
	dispose() {
		for (const { node } of this.parts) {
			node.matrix.fromArray(node.userData[REST]);
			node.matrix.decompose(node.position, node.quaternion, node.scale);
			node.matrixAutoUpdate = true;
			delete node.userData[REST];
		}
		this.parts = [];
	}
}
