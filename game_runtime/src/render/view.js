// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

const forward = new THREE.Vector3();
const eye = new THREE.Vector3();

/**
 * The camera for a game with no camera system: the scene's own camera if the
 * file brought one, else one that looks at the player, else at everything.
 */
export function makeDefaultCamera(game) {
	const camera = new THREE.PerspectiveCamera((game.manifest.camera && game.manifest.camera.fov) || 55, 1, 0.1, 5000);
	camera.name = 'MixarDefaultCamera';
	const own = (game.platform.cameras || []).find((item) => item.isPerspectiveCamera);
	if (own) {
		own.updateWorldMatrix(true, false);
		own.matrixWorld.decompose(camera.position, camera.quaternion, new THREE.Vector3());
		camera.fov = own.fov;
		camera.updateMatrixWorld();
		return camera;
	}
	const target = game.player ? game.player.object3d : game.scene;
	const box = new THREE.Box3();
	target.updateWorldMatrix(true, true);
	target.traverseVisible((object) => {
		if (object.isMesh && !object.isSkyMesh) box.expandByObject(object, false);
	});
	if (box.isEmpty()) box.setFromCenterAndSize(target.getWorldPosition(new THREE.Vector3()), new THREE.Vector3(2, 2, 2));
	const centre = box.getCenter(new THREE.Vector3());
	const radius = Math.max(box.getSize(new THREE.Vector3()).length() / 2, 0.5);
	const distance = (radius / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2))) * (game.player ? 1.6 : 1);
	camera.position.set(0.55, 0.45, 0.8).normalize().multiplyScalar(distance).add(centre);
	camera.lookAt(centre);
	camera.far = Math.max(5000, distance * 4);
	camera.updateProjectionMatrix();
	camera.updateMatrixWorld();
	return camera;
}

/**
 * The point the shadows should be sharpest around, and how far the camera is
 * from it: the camera's target, else the player, else a point ahead. Writes
 * the point to `out` and returns the distance.
 */
export function viewFocus(game, camera, out) {
	eye.setFromMatrixPosition(camera.matrixWorld);
	forward.set(0, 0, -1).transformDirection(camera.matrixWorld);
	let target = game.camera ? game.camera.target : null;
	if (typeof target === 'string') target = game.find(target);
	if (!target) target = game.player;
	const object = target && (target.isObject3D ? target : target.object3d);
	let distance;
	if (object) {
		out.setFromMatrixPosition(object.matrixWorld);
		distance = eye.distanceTo(out);
	} else if (target && target.isVector3) {
		distance = eye.distanceTo(out.copy(target));
	} else {
		distance = 10;
		out.copy(eye).addScaledVector(forward, distance);
	}
	// More of what is on screen lies beyond the target than before it.
	forward.y = 0;
	if (forward.lengthSq() > 1e-6) out.addScaledVector(forward.normalize(), Math.min(distance, 25));
	return distance;
}
