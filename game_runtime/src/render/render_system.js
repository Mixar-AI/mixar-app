// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { System } from '../core/system.js';
import { createGpu } from './gpu.js';
import { FrameDrawer } from './post.js';
import { FrameMonitor, PRESETS, lower } from './quality.js';
import { Surroundings } from './sky.js';
import { SunRig } from './sun.js';
import { makeDefaultCamera, viewFocus } from './view.js';

const TONE_MAPPING = {
	agx: THREE.AgXToneMapping,
	aces: THREE.ACESFilmicToneMapping,
	neutral: THREE.NeutralToneMapping,
	none: THREE.NoToneMapping,
};
/** How long the first frame may wait for shaders before the game starts anyway. */
const WARM_UP_MS = 20000;

/** Whether the browser is drawing this page, and so handing out animation frames. */
const isAnimating = () => new Promise((resolve) => {
	const timer = setTimeout(() => resolve(false), 500);
	requestAnimationFrame(() => {
		clearTimeout(timer);
		resolve(true);
	});
});

/**
 * Draws the game, last in every frame, also while it is paused or over.
 * `game.render`: `renderer`, `backend`, `quality`, `sun`, `renderOnce()`,
 * `captureFrame()`.
 */
export class RenderSystem extends System {
	static id = 'render';
	static order = 1000;
	static runsWhenPaused = true;
	static headless = false;

	constructor(game) {
		super(game);
		this.renderer = null;
		this.backend = null;
		this.preset = PRESETS.medium;
		this.sun = null;
		this.surroundings = null;
		this._gpu = null;
		this._ownsGpu = false;
		this._drawer = null;
		this._defaultCamera = null;
		this._focus = new THREE.Vector3();
		this._size = { width: 0, height: 0 };
		this._last = 0;
		this._monitor = null;
	}

	get settings() {
		return this.game.manifest.settings.render;
	}
	get quality() {
		return this.preset.name;
	}
	/** The camera the frame is drawn from. */
	get camera() {
		const active = this.game.camera && this.game.camera.active;
		if (active) return active;
		if (!this._defaultCamera) this._defaultCamera = makeDefaultCamera(this.game);
		return this._defaultCamera;
	}

	async init() {
		const { game, settings } = this;
		const { platform } = game;
		this._gpu = platform.gpu || null;
		if (!this._gpu) {
			this._gpu = await createGpu({ container: platform.container || document.body, quality: settings.quality });
			this._ownsGpu = true;
			platform.canvas = this._gpu.canvas;
		}
		this.renderer = this._gpu.renderer;
		this.backend = this._gpu.backend;
		this.preset = this._gpu.preset;
		if (settings.quality === 'auto') this._monitor = new FrameMonitor();

		const { renderer } = this;
		renderer.toneMapping = TONE_MAPPING[settings.tone_mapping] ?? THREE.AgXToneMapping;
		renderer.toneMappingExposure = settings.exposure;
		renderer.outputColorSpace = THREE.SRGBColorSpace;
		renderer.shadowMap.enabled = settings.shadows;
		renderer.shadowMap.type = THREE.PCFShadowMap;
		this._drawer = new FrameDrawer(renderer, game.scene);
		this._drawer.setBloom(this.preset.bloom ? settings.bloom : 0);
		this._lightScene();
		this._resize();
	}

	/**
	 * The scene's own directional light is the sun if there is one. Otherwise
	 * the manifest's sun is added, unless it was only the default and the
	 * scene has other lights of its own.
	 */
	_lightScene() {
		const { game, settings } = this;
		const own = game.platform.lights || [];
		const brightest = own.filter((light) => light.isDirectionalLight).sort((a, b) => b.intensity - a.intensity)[0];
		const asked = settings.sun && !settings.sun.auto;
		const wanted = settings.sun && (asked || own.length === 0);
		if (wanted || brightest) {
			this.sun = new SunRig(game.scene, { shadows: settings.shadows, preset: this.preset });
			if (wanted) this.sun.setAngles(settings.sun);
			else this.sun.follow(brightest);
		}
		this.surroundings = new Surroundings(this.renderer, game.scene);
		this.surroundings.apply(settings, this.sun ? this.sun.direction : new THREE.Vector3(0.35, 0.7, 0.6).normalize());
	}

	/** Compile the shaders and draw once under the loading screen, so play does not start with a stall. */
	async ready() {
		const culled = [];
		this.game.scene.traverse((object) => {
			if (object.isMesh && object.frustumCulled) culled.push(object);
		});
		for (const object of culled) object.frustumCulled = false;
		this._place();
		// On WebGL 2 three waits for shaders with animation frames. A hidden tab gets none, and what is
		// still waiting is never drawn, so there the first draw compiles everything itself.
		if (this.backend === 'webgpu' || (await isAnimating())) {
			let timer = 0;
			const late = new Promise((resolve) => (timer = setTimeout(resolve, WARM_UP_MS)));
			try {
				await Promise.race([this._drawer.compile(this.camera), late]);
			} catch (error) {
				console.warn(`[mixar] shader warm-up: ${error && error.message}`);
			}
			clearTimeout(timer);
		}
		for (const object of culled) object.frustumCulled = true;
		this.renderOnce();
	}

	lateUpdate() {
		const now = performance.now();
		if (this._monitor && this.game.state === 'playing' && this._monitor.add(now - this._last)) this._stepDown();
		this._last = now;
		this._place();
		this._drawer.draw(this.camera);
	}

	/** Draw the current state now, outside the frame loop: for a capture, or while the tab is hidden. */
	renderOnce() {
		// Shadows and passes update once per three frame, which only advances with the browser's animation frames.
		const nodes = this.renderer._nodes;
		if (nodes && nodes.nodeFrame) nodes.nodeFrame.update();
		this._place();
		this._drawer.draw(this.camera);
	}

	/**
	 * A picture of the current state: `{ dataUrl, width, height }`. `type` is `image/jpeg` or
	 * `image/png`. Only the 3D view: the HUD is HTML on top of the canvas.
	 */
	async captureFrame({ width = 1024, type = 'image/jpeg', quality = 0.85 } = {}) {
		this.renderOnce();
		// The canvas only holds its picture until this task ends, so copy it before any await.
		const source = this.renderer.domElement;
		const scale = Math.min(1, Math.max(16, width) / source.width);
		const copy = document.createElement('canvas');
		copy.width = Math.max(1, Math.round(source.width * scale));
		copy.height = Math.max(1, Math.round(source.height * scale));
		const context = copy.getContext('2d');
		context.imageSmoothingQuality = 'high';
		context.drawImage(source, 0, 0, copy.width, copy.height);
		const mime = String(type).includes('png') ? 'image/png' : 'image/jpeg';
		return { dataUrl: copy.toDataURL(mime, quality), width: copy.width, height: copy.height };
	}

	/** Fit the canvas, the camera's shape, the sky and the shadows to this frame. */
	_place() {
		this._resize();
		const { camera } = this;
		const aspect = this._size.width / this._size.height;
		if (camera.isPerspectiveCamera && Math.abs(camera.aspect - aspect) > 1e-4) {
			camera.aspect = aspect;
			camera.updateProjectionMatrix();
		}
		camera.updateWorldMatrix(true, false);
		this.surroundings.update(camera);
		if (this.sun) this.sun.update(this._focus, viewFocus(this.game, camera, this._focus));
	}

	_resize() {
		const { container } = this.game.platform;
		const canvas = this.renderer.domElement;
		const box = container || canvas;
		// A hidden or unlaid-out page has no size; draw at a normal one so a capture still works.
		const width = Math.round(box.clientWidth) || 1280;
		const height = Math.round(box.clientHeight) || 720;
		const ratio = Math.min(globalThis.devicePixelRatio || 1, this.preset.pixelRatio);
		if (width === this._size.width && height === this._size.height && ratio === this.renderer.getPixelRatio()) return;
		this._size = { width, height };
		this.renderer.setPixelRatio(ratio);
		this.renderer.setSize(width, height, false);
	}

	/** Once, for a game on automatic quality whose frames are slow. */
	_stepDown() {
		const name = lower(this.preset.name);
		if (name === this.preset.name) return;
		console.info(`[mixar] slow frames: quality ${this.preset.name} -> ${name}`);
		this.preset = PRESETS[name];
		// A restart on this page starts from here.
		this._gpu.preset = this.preset;
		if (this.sun) this.sun.applyPreset(this.preset);
		if (!this.preset.bloom) this._drawer.setBloom(0);
	}

	snapshot() {
		return { backend: this.backend, quality: this.quality, width: this._size.width, height: this._size.height };
	}

	dispose() {
		if (this._drawer) this._drawer.dispose();
		if (this.surroundings) this.surroundings.dispose();
		if (this.sun) this.sun.dispose();
		if (this._ownsGpu && this.renderer) {
			this.renderer.dispose();
			this.renderer.domElement.remove();
		}
	}
}
