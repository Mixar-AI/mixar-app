// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';
import { color, float, mix, normalLocal, saturation, smoothstep, vec4 } from 'three/tsl';
import { SkyMesh } from 'three/addons/objects/SkyMesh.js';

// The sky model's numbers suit a camera with an exposure of its own. These bring them to the scene's:
// as seen, and as light, where the full blue of a clear sky would tint every shadow.
const SKY_SEEN = 0.6;
const SKY_LIGHT = 0.3;
const SKY_LIGHT_SATURATION = 0.5;

/**
 * What surrounds the scene: the sky you see, the light it gives (an
 * environment map made from it) and the fog.
 *
 * `sky`: `procedural` (also `auto`) a daylight sky that follows the sun's
 * angles; `color` one flat colour; `none` black. All three light the scene:
 * the last two with a soft gradient, so nothing is ever fully dark unless
 * `environment_intensity` is 0.
 */
export class Surroundings {
	constructor(renderer, scene) {
		this.renderer = renderer;
		this.scene = scene;
		this.sky = null;
		this._environment = null;
		this._sunDirection = new THREE.Vector3(0, 1, 0);
	}

	/** `settings`: the manifest's settings.render. `direction`: towards the sun. */
	apply(settings, direction) {
		this.clear();
		this._sunDirection.copy(direction);
		const { scene } = this;
		if (settings.sky === 'procedural' || settings.sky === 'auto') {
			this.sky = this._makeSky(1000);
			this.sky.material.colorNode = this.sky.material.colorNode.mul(SKY_SEEN);
			scene.add(this.sky);
		} else {
			scene.background = new THREE.Color(settings.sky === 'color' ? settings.sky_color : '#000000');
		}
		if (settings.environment_intensity > 0) {
			this._environment = this._makeEnvironment(settings);
			scene.environment = this._environment.texture;
			scene.environmentIntensity = settings.environment_intensity;
		}
		scene.fog = makeFog(settings.fog);
	}

	/** Keep the sky around the camera, however far it travels. */
	update(camera) {
		if (this.sky) this.sky.position.setFromMatrixPosition(camera.matrixWorld);
	}

	_makeSky(size) {
		const sky = new SkyMesh();
		sky.name = 'MixarSky';
		sky.scale.setScalar(size);
		sky.frustumCulled = false;
		sky.renderOrder = -1000;
		sky.turbidity.value = 3;
		sky.rayleigh.value = 1.2;
		sky.mieCoefficient.value = 0.004;
		sky.mieDirectionalG.value = 0.8;
		sky.cloudCoverage.value = 0.35;
		sky.cloudDensity.value = 0.4;
		sky.sunPosition.value.copy(this._sunDirection);
		return sky;
	}

	_makeEnvironment(settings) {
		const scene = new THREE.Scene();
		const made = [];
		if (this.sky) {
			const sky = this._makeSky(100);
			// The sun is a light of its own; its disc here would only add bright speckles, and clouds noise.
			sky.showSunDisc.value = 0;
			sky.cloudCoverage.value = 0;
			sky.material.colorNode = vec4(saturation(sky.material.colorNode.rgb, SKY_LIGHT_SATURATION).mul(SKY_LIGHT), 1);
			made.push(sky, groundBowl('#6f6a5f'));
		} else {
			made.push(gradientBowl(settings.sky === 'color' ? settings.sky_color : '#8d939c'));
		}
		scene.add(...made);
		const generator = new THREE.PMREMGenerator(this.renderer);
		const target = generator.fromScene(scene, 0.03, 0.1, 500);
		generator.dispose();
		for (const mesh of made) {
			mesh.geometry.dispose();
			mesh.material.dispose();
		}
		return target;
	}

	clear() {
		const { scene } = this;
		if (this.sky) {
			scene.remove(this.sky);
			this.sky.geometry.dispose();
			this.sky.material.dispose();
			this.sky = null;
		}
		if (this._environment) this._environment.dispose();
		this._environment = null;
		scene.background = null;
		scene.environment = null;
		scene.fog = null;
	}

	dispose() {
		this.clear();
	}
}

/** The lower half of the environment, so a scene is not lit from below as if it hung in the sky. */
function groundBowl(tint) {
	const material = new THREE.MeshBasicNodeMaterial({ side: THREE.BackSide });
	material.colorNode = color(tint).mul(0.3);
	return new THREE.Mesh(new THREE.SphereGeometry(40, 32, 8, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2), material);
}

/** Bright overhead, dimmer towards the ground, in one tint. */
function gradientBowl(tint) {
	const material = new THREE.MeshBasicNodeMaterial({ side: THREE.BackSide });
	const height = normalLocal.y;
	material.colorNode = color(tint).mul(mix(float(0.25), float(1), smoothstep(-0.4, 0.6, height)));
	return new THREE.Mesh(new THREE.SphereGeometry(40, 32, 16), material);
}

function makeFog(fog) {
	if (!fog) return null;
	const tint = new THREE.Color(fog.color);
	return fog.density !== undefined ? new THREE.FogExp2(tint, fog.density) : new THREE.Fog(tint, fog.near, fog.far);
}
