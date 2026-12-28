// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

const DISTANCE = 250;
const UP = new THREE.Vector3(0, 1, 0);
const NORTH = new THREE.Vector3(0, 0, 1);
const ORIGIN = new THREE.Vector3();

/**
 * Towards the sun, a unit vector. `elevation` is degrees above the horizon,
 * `azimuth` degrees from +Z towards +X.
 */
export function sunDirection(elevation, azimuth, out = new THREE.Vector3()) {
	const e = THREE.MathUtils.degToRad(elevation);
	const a = THREE.MathUtils.degToRad(azimuth);
	return out.set(Math.cos(e) * Math.sin(a), Math.sin(e), Math.cos(e) * Math.cos(a)).normalize();
}

/** How wide the shadowed area should be for a camera this far from what it looks at, in steps so it does not shimmer. */
export function shadowReach(distance, previous = 0) {
	const wanted = Math.min(Math.max(distance * 4, 16), 110);
	if (previous && wanted > previous * 0.6 && wanted <= previous) return previous;
	return 2 ** (Math.ceil(Math.log2(wanted) * 2) / 2);
}

/**
 * The game's one shadow-casting light. Its shadow covers a square around
 * what the camera looks at and moves with it in whole shadow texels, so
 * edges do not crawl. It is lit either by the manifest's sun angles or by a
 * directional light that came with the scene, which it then stands in for.
 */
export class SunRig {
	constructor(scene, { shadows, preset }) {
		this.scene = scene;
		this.direction = sunDirection(45, 30);
		this.light = new THREE.DirectionalLight(0xffffff, 3);
		this.light.name = 'MixarSun';
		this._source = null;
		this._reach = 0;
		this._toLight = new THREE.Matrix4();
		this._fromLight = new THREE.Matrix4();
		this._focus = new THREE.Vector3();
		const { shadow } = this.light;
		this.light.castShadow = shadows;
		shadow.camera.near = 1;
		shadow.camera.far = DISTANCE * 2;
		shadow.bias = -0.0002;
		this.applyPreset(preset);
		scene.add(this.light, this.light.target);
	}

	applyPreset(preset) {
		const { shadow } = this.light;
		// three resizes the shadow map itself from this, the next time it draws it.
		shadow.mapSize.set(preset.shadowMapSize, preset.shadowMapSize);
		shadow.radius = preset.shadowRadius;
		this._reach = 0;
	}

	/** `sun`: the manifest's { elevation, azimuth, intensity, color }. It fades out as it sets. */
	setAngles(sun) {
		sunDirection(sun.elevation, sun.azimuth, this.direction);
		this.light.color.set(sun.color);
		this.light.intensity = sun.intensity * THREE.MathUtils.clamp((sun.elevation + 2) / 8, 0, 1);
	}

	/** Stand in for a directional light of the scene: hide it, and copy its colour, strength and direction each frame. */
	follow(source) {
		this._source = source;
		source.layers.disableAll();
		this._copySource();
	}

	_copySource() {
		const source = this._source;
		source.updateWorldMatrix(true, false);
		// A glTF light shines along its own -Z, so the sun is towards +Z.
		this.direction.set(0, 0, 1).transformDirection(source.matrixWorld);
		this.light.color.copy(source.color);
		let shown = true;
		for (let object = source; object; object = object.parent) shown = shown && object.visible;
		this.light.intensity = shown ? source.intensity : 0;
	}

	/** `focus`: what the camera looks at. `distance`: how far the camera is from it. */
	update(focus, distance) {
		if (this._source) this._copySource();
		const { light } = this;
		const { shadow } = light;
		const reach = shadowReach(distance, this._reach);
		const texel = (2 * reach) / shadow.mapSize.x;
		if (reach !== this._reach) {
			this._reach = reach;
			const box = shadow.camera;
			box.left = box.bottom = -reach;
			box.right = box.top = reach;
			box.updateProjectionMatrix();
			shadow.normalBias = texel * 1.5;
		}
		const up = Math.abs(this.direction.y) > 0.999 ? NORTH : UP;
		this._fromLight.lookAt(this.direction, ORIGIN, up);
		this._toLight.copy(this._fromLight).invert();
		this._focus.copy(focus).applyMatrix4(this._toLight);
		this._focus.x = Math.round(this._focus.x / texel) * texel;
		this._focus.y = Math.round(this._focus.y / texel) * texel;
		this._focus.applyMatrix4(this._fromLight);
		light.target.position.copy(this._focus);
		light.position.copy(this._focus).addScaledVector(this.direction, DISTANCE);
		light.target.updateMatrixWorld();
		light.updateMatrixWorld();
	}

	dispose() {
		this.scene.remove(this.light, this.light.target);
		this.light.dispose();
	}
}
