// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { resolvePreset } from './quality.js';

/**
 * Make the renderer: WebGPU when the browser gives an adapter, WebGL 2
 * otherwise. Returns `{ renderer, canvas, backend, hint, preset, onLost }`;
 * throws an error with `code: 'no-gpu'` when neither works.
 *
 * The shell makes it once, before the game, and keeps it across restarts:
 * a failure must reach the page's error panel, and a new GPU device per
 * restart is slow.
 */
export async function createGpu({ container, quality = 'auto' }) {
	const probe = await probeAdapter();
	let gpu = null;
	if (probe) gpu = await tryRenderer(container, quality, false, probe);
	if (!gpu) gpu = await tryRenderer(container, quality, true, webglName());
	if (gpu) return gpu;
	const error = new Error('This browser cannot draw 3D graphics: it has neither WebGPU nor WebGL 2.');
	error.code = 'no-gpu';
	throw error;
}

/** One attempt, on its own canvas: a canvas that has given out one kind of context cannot give another. */
async function tryRenderer(container, quality, forceWebGL, description) {
	const canvas = document.createElement('canvas');
	canvas.style.cssText = 'display:block;position:absolute;inset:0;width:100%;height:100%;outline:none;touch-action:none';
	canvas.tabIndex = 0;
	const hint = makeHint(forceWebGL ? 'webgl2' : 'webgpu', description);
	const preset = resolvePreset(quality, hint);
	let renderer = null;
	try {
		renderer = new THREE.WebGPURenderer({
			canvas,
			alpha: false,
			antialias: preset.samples > 0,
			samples: preset.samples,
			forceWebGL,
			powerPreference: 'high-performance',
		});
		await renderer.init();
	} catch (error) {
		console.warn(`[mixar] ${forceWebGL ? 'WebGL 2' : 'WebGPU'} could not start: ${error && error.message}`);
		return null;
	}
	container.appendChild(canvas);
	// three falls back to WebGL 2 by itself in some cases, so ask what it ended up with.
	const backend = renderer.backend.isWebGPUBackend ? 'webgpu' : 'webgl2';
	const gpu = { renderer, canvas, backend, hint: { ...hint, backend }, preset, onLost: null };
	const logLoss = renderer.onDeviceLost;
	renderer.onDeviceLost = (info) => {
		logLoss.call(renderer, info);
		if (gpu.onLost) gpu.onLost(info);
	};
	return gpu;
}

/** The adapter's name, or null when there is no WebGPU here. */
async function probeAdapter() {
	const api = globalThis.navigator && navigator.gpu;
	if (!api) return null;
	try {
		const adapter = await api.requestAdapter({ powerPreference: 'high-performance' });
		if (!adapter) return null;
		const info = adapter.info || {};
		return [info.vendor, info.architecture, info.device, info.description].filter(Boolean).join(' ') || 'webgpu';
	} catch {
		return null;
	}
}

/** The WebGL renderer's name, read from a throwaway canvas. */
function webglName() {
	try {
		const gl = document.createElement('canvas').getContext('webgl2');
		if (!gl) return '';
		const names = gl.getExtension('WEBGL_debug_renderer_info');
		const name = String(gl.getParameter(names ? names.UNMASKED_RENDERER_WEBGL : gl.RENDERER));
		const loser = gl.getExtension('WEBGL_lose_context');
		if (loser) loser.loseContext();
		return name;
	} catch {
		return '';
	}
}

function makeHint(backend, description) {
	const nav = globalThis.navigator || {};
	return {
		backend,
		gpu: description.toLowerCase(),
		cores: nav.hardwareConcurrency || 0,
		memoryGb: typeof nav.deviceMemory === 'number' ? nav.deviceMemory : null,
		mobile: (nav.userAgentData && nav.userAgentData.mobile) || /Mobi|Android|iPhone|iPad/.test(nav.userAgent || ''),
	};
}
