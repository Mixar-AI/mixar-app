// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';
import { clone as cloneSkinned } from 'three/addons/utils/SkeletonUtils.js';

import { createGpu } from '../render/gpu.js';
import { Game } from './game.js';
import { SceneSource, collectResources } from './loader.js';
import { LoadingScreen, showErrorPanel } from './loading_screen.js';
import { normalizeManifest } from './manifest.js';
import { runGlobalScripts } from './script.js';
import { ScriptFiles } from './script_files.js';
import { makeStorage } from './storage.js';
import { ENGINE_VERSION, MANIFEST_FORMAT } from './version.js';

/** A system that cannot start leaves nothing to play; every other error only switches its owner off. */
const VITAL = ['system:render', 'system:physics'];

let current = null;

/**
 * Start the game in this page. `index.html` calls it with no arguments.
 * Returns the shell; the running game is `window.__mixar.game`.
 *
 * It never rejects: a failure ends in a message on the page (and in the
 * returned shell's `error`).
 */
export async function boot({ manifestUrl = './game.json', container = null } = {}) {
	if (current) current.dispose();
	const shell = new Shell(manifestUrl, container || document.getElementById('mixar-game') || document.body);
	current = shell;
	window.__mixar = { game: null, boot, version: ENGINE_VERSION };
	await shell.open();
	return shell;
}

/** Owns what outlives one run of the game: the page, the renderer, the downloaded files and the frame loop. */
class Shell {
	constructor(manifestUrl, container) {
		this.manifestUrl = new URL(manifestUrl, document.baseURI).href;
		this.baseUrl = new URL('.', this.manifestUrl).href;
		this.container = container;
		this.game = null;
		this.manifest = null;
		this.error = null;
		this.loading = new LoadingScreen(container, document.title);
		this._gpu = null;
		this._source = null;
		this._resources = new Set();
		this._scripts = new ScriptFiles(this.baseUrl);
		this._frame = 0;
		this._last = 0;
		this._restarting = false;
		this._disposed = false;
		this._issues = [];
		this._storage = null;
		if (getComputedStyle(container).position === 'static') container.style.position = 'relative';
	}

	async open() {
		try {
			this.loading.progress(0.03, 'Loading');
			await this._loadManifest();
			this._source = new SceneSource(this.manifest.scene ? new URL(this.manifest.scene, this.baseUrl).href : null, this.baseUrl);
			this._storage = makeStorage(new URL(this.baseUrl).pathname);
			const { quality } = this.manifest.settings.render;
			const [gpu, , importScript] = await Promise.all([
				createGpu({ container: this.container, quality }),
				this._source.fetch((loaded, total) => {
					// A host that compresses the file reports a smaller total than what arrives.
					this.loading.progress(0.1 + 0.55 * (total ? Math.min(1, loaded / total) : 0.5));
				}),
				this._scripts.load(this.manifest),
			]);
			this._gpu = gpu;
			gpu.onLost = () => this._fail(new Error('The graphics device was lost'), 'The game stopped');
			if (this._disposed) return;
			await this._run({ importScript });
		} catch (error) {
			this._fail(error);
		}
	}

	async _loadManifest() {
		const response = await fetch(this.manifestUrl, { cache: 'no-cache' });
		if (!response.ok) throw new Error(`game.json could not be loaded (${response.status})`);
		let raw = null;
		try {
			raw = await response.json();
		} catch (error) {
			throw new Error(`game.json is not valid JSON: ${error.message}`);
		}
		if (!raw || raw.format !== MANIFEST_FORMAT) {
			throw new Error(`This game was made for another version of the engine (${raw && raw.format}).`);
		}
		const { manifest, errors, warnings } = normalizeManifest(raw);
		this.manifest = manifest;
		this._issues = errors;
		for (const warning of warnings) console.warn(`[mixar] game.json: ${warning}`);
		this.loading.applyTheme(manifest.theme);
		this.loading.progress(0.1);
	}

	/** Make the game from the manifest and start it. Runs again for each restart, with a new scene and its scripts run afresh. */
	async _run({ again = false, importScript = null } = {}) {
		// The scripts come before the Game, which copies the registry they add to.
		const [loaded, load] = await Promise.all([this._source.instantiate(), importScript || this._scripts.load(this.manifest)]);
		this._source.releaseDecoder();
		this.loading.progress(0.75, 'Starting');
		const scene = new THREE.Scene();
		if (loaded.root) scene.add(loaded.root);
		scene.updateMatrixWorld(true);
		this._resources = collectResources(loaded.root);

		const manifest = structuredClone(this.manifest);
		// "Play again" goes straight back to playing.
		if (again) manifest.screens.title = false;
		const game = new Game(manifest, {
			scene,
			cloneObject: cloneSkinned,
			platform: {
				canvas: this._gpu.canvas,
				container: this.container,
				baseUrl: this.baseUrl,
				nodes: loaded.nodes,
				animations: loaded.animations,
				gltf: loaded.gltf,
				cameras: loaded.cameras,
				lights: loaded.lights,
				gpu: this._gpu,
				storage: this._storage,
				importScript: load,
			},
		});
		this.game = game;
		window.__mixar.game = game;
		game.on('error', ({ where, message, stack }) => {
			if (VITAL.some((system) => where.startsWith(system))) this._fail({ message, stack }, 'The game stopped');
		});
		game.on('restart', () => this._restartSoon());
		for (const issue of this._issues) game.reportError(new Error(issue), 'manifest');

		await runGlobalScripts(game);
		this.loading.progress(0.8);
		await game.init();
		if (this._disposed || this.error) return;
		this.loading.progress(1);
		this.loading.hide();
		this._startLoop();
		// The ui system opens the title screen and starts the game from it; without one, play begins now.
		if (!(game.ui && manifest.screens.title) && game.state === 'ready') game.start();
	}

	/** A script asks for a restart from inside a step, so wait until that step has returned. */
	_restartSoon() {
		if (this._restarting || this._disposed) return;
		this._restarting = true;
		setTimeout(async () => {
			// Only show the loading screen when a restart is slow enough to notice.
			const slow = setTimeout(() => this.loading.show(), 600);
			try {
				this._stopGame();
				await this._run({ again: true });
			} catch (error) {
				this._fail(error);
			} finally {
				clearTimeout(slow);
				if (!this.error) this.loading.hide();
				this._restarting = false;
			}
		}, 0);
	}

	_startLoop() {
		cancelAnimationFrame(this._frame);
		this._last = performance.now();
		const tick = (now) => {
			this._frame = requestAnimationFrame(tick);
			const seconds = (now - this._last) / 1000;
			this._last = now;
			this.game.frame(seconds);
		};
		this._frame = requestAnimationFrame(tick);
	}

	_stopGame() {
		cancelAnimationFrame(this._frame);
		if (this.game) {
			collectResources(this.game.scene, this._resources);
			this.game.dispose();
		}
		for (const resource of this._resources) resource.dispose();
		this._resources.clear();
		this.game = null;
	}

	_fail(error, title = 'The game could not start') {
		if (this.error || this._disposed) return;
		this.error = error;
		cancelAnimationFrame(this._frame);
		console.error('[mixar]', error);
		this.loading.hide();
		const noGpu = error && error.code === 'no-gpu';
		showErrorPanel(this.container, {
			title: noGpu ? '3D graphics are not available' : title,
			message: noGpu
				? 'This game needs WebGPU or WebGL 2. Update your browser, turn on hardware acceleration in its settings, or try another browser.'
				: 'Something went wrong. Reloading the page may help.',
			detail: noGpu ? '' : String((error && error.message) || error),
		});
	}

	dispose() {
		this._disposed = true;
		this._stopGame();
		if (this._gpu) {
			this._gpu.renderer.dispose();
			this._gpu.canvas.remove();
		}
	}
}
