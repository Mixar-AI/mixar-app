// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { DRACOLoader } from 'three/addons/loaders/DRACOLoader.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

import { mapNodeNames } from './node_map.js';

/**
 * Blender's glTF exporter writes punctual lights in physical units: watts
 * times 683 lm/W. three.js draws intensities as they are, so dividing by the
 * same number gives back the light the author saw.
 */
const WATTS_TO_LUMENS = 683;

/** Ground seen at a shallow angle stays sharp; the backends clamp this to what the GPU has. */
const ANISOTROPY = 8;

const EMPTY = { root: null, nodes: new Map(), animations: [], gltf: null, cameras: [], lights: [] };

/**
 * Loads a build folder's GLB and keeps its bytes, so a restart can make a
 * fresh copy of the scene (play moves, hides and destroys its objects)
 * without downloading it again.
 */
export class SceneSource {
	/** `url`: the GLB's absolute URL, or null for a game made only of primitives. `baseUrl`: where the Draco files are. */
	constructor(url, baseUrl) {
		this.url = url;
		this.baseUrl = baseUrl;
		this._bytes = null;
		this._draco = null;
	}

	/** Download once. `onProgress(loaded, total)`; `total` is 0 when the host does not say. */
	async fetch(onProgress = () => {}) {
		if (!this.url || this._bytes) return;
		const response = await fetch(this.url);
		if (!response.ok) throw new Error(`The scene could not be loaded (${response.status})`);
		this._bytes = await readAll(response, onProgress);
	}

	/** A new copy of the scene: `{ root, nodes, animations, gltf, cameras, lights }`. */
	async instantiate() {
		if (!this.url) return { ...EMPTY, nodes: new Map() };
		await this.fetch();
		const loader = new GLTFLoader();
		loader.setDRACOLoader(this._decoder());
		const gltf = await loader.parseAsync(this._bytes, this.baseUrl);
		return prepareScene(gltf);
	}

	/** One decoder for the page. Its workers are made from a blob, which the play host's policy allows. */
	_decoder() {
		if (!this._draco) {
			this._draco = new DRACOLoader();
			this._draco.setDecoderPath({
				js: new URL('draco_wasm_wrapper.js', this.baseUrl).href,
				wasm: new URL('draco_decoder.wasm', this.baseUrl).href,
			});
			this._draco.setWorkerLimit(Math.min(4, Math.max(1, (globalThis.navigator?.hardwareConcurrency || 4) - 1)));
		}
		return this._draco;
	}

	/** Stop the decoder's workers once a scene is made; a restart starts them again. */
	releaseDecoder() {
		if (this._draco) this._draco.dispose();
		this._draco = null;
	}
}

/** Name map, light units and shadows for a parsed glTF. Works on what GLTFLoader returns, in Node too. */
export function prepareScene(gltf) {
	const root = gltf.scene;
	const lights = [];
	const cameras = [];
	root.traverse((object) => {
		if (object.isLight) {
			object.intensity /= WATTS_TO_LUMENS;
			// Only the sun casts shadows; the renderer's sun rig does that for it (render/sun.js).
			object.castShadow = false;
			lights.push(object);
		} else if (object.isCamera) {
			cameras.push(object);
		} else if (object.isMesh) {
			const materials = Array.isArray(object.material) ? object.material : [object.material];
			object.castShadow = materials.some((material) => material && !material.transparent && !(material.transmission > 0));
			object.receiveShadow = true;
			for (const texture of materials.flatMap(texturesOf)) texture.anisotropy = ANISOTROPY;
			// A skinned mesh's bounds are its rest pose's, so culling would drop it when the pose leaves them.
			if (object.isSkinnedMesh) object.frustumCulled = false;
		}
	});
	return {
		root,
		nodes: mapNodeNames(gltf.parser.json, gltf.parser.associations),
		animations: gltf.animations || [],
		gltf,
		cameras: cameras.sort((a, b) => Number(isTaggedActive(b)) - Number(isTaggedActive(a))),
		lights,
	};
}

/** The exporter tags Blender's active camera with a custom property on the camera's node. */
function isTaggedActive(camera) {
	return !!(camera.userData.mixar_active_camera || (camera.parent && camera.parent.userData.mixar_active_camera));
}

const texturesOf = (material) => Object.values(material || {}).filter((value) => value && value.isTexture);

/**
 * Everything under `root` that holds GPU memory, added to `found`. Collect it
 * before the game is disposed: destroying an entity takes its object out of
 * the scene, where nothing would find it any more.
 */
export function collectResources(root, found = new Set()) {
	if (!root) return found;
	root.traverse((object) => {
		if (object.geometry) found.add(object.geometry);
		if (object.skeleton) found.add(object.skeleton);
		for (const material of [].concat(object.material || [])) {
			found.add(material);
			for (const texture of texturesOf(material)) found.add(texture);
		}
	});
	return found;
}

async function readAll(response, onProgress) {
	const total = Number(response.headers.get('content-length')) || 0;
	if (!response.body || !response.body.getReader) return response.arrayBuffer();
	const reader = response.body.getReader();
	const chunks = [];
	let loaded = 0;
	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		chunks.push(value);
		loaded += value.byteLength;
		onProgress(loaded, total);
	}
	const bytes = new Uint8Array(loaded);
	let at = 0;
	for (const chunk of chunks) {
		bytes.set(chunk, at);
		at += chunk.byteLength;
	}
	return bytes.buffer;
}
