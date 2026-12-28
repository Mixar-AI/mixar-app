// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';
import { float, pass, step, vec4 } from 'three/tsl';
import { bloom } from 'three/addons/tsl/display/BloomNode.js';

/**
 * Draws the frame: straight to the canvas, or through a bloom pass when the
 * game asks for one. Tone mapping and the output colour space are the
 * renderer's own in both cases.
 */
export class FrameDrawer {
	constructor(renderer, scene) {
		this.renderer = renderer;
		this.scene = scene;
		this.strength = 0;
		this._pipeline = null;
		this._nodes = [];
		this._camera = null;
	}

	setBloom(strength) {
		this.strength = strength;
		this._drop();
	}

	draw(camera) {
		if (!(this.strength > 0)) {
			this.renderer.render(this.scene, camera);
			return;
		}
		if (!this._pipeline || this._camera !== camera) this._build(camera);
		this._pipeline.render();
	}

	/** Compile every material the scene draws, without stopping the page. */
	async compile(camera) {
		if (this.strength > 0) {
			this._build(camera);
			await this._nodes[0].compileAsync(this.renderer);
		} else {
			await this.renderer.compileAsync(this.scene, camera);
		}
	}

	_build(camera) {
		this._drop();
		this._camera = camera;
		const scenePass = pass(this.scene, camera);
		const lit = scenePass.getTextureNode('output');
		// The daylight sky is brighter than any threshold and would haze the whole frame, so only what stands in front of it glows.
		const solid = float(1).sub(step(0.99999, scenePass.getTextureNode('depth').x));
		const glow = bloom(vec4(lit.rgb.mul(solid), 1), this.strength, 0.4, 0.9);
		this._nodes = [scenePass, glow];
		this._pipeline = new THREE.RenderPipeline(this.renderer, lit.add(glow));
	}

	_drop() {
		for (const node of this._nodes) node.dispose();
		if (this._pipeline) this._pipeline.dispose();
		this._nodes = [];
		this._pipeline = null;
	}

	dispose() {
		this._drop();
	}
}
