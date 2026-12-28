// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Serve a sample as a finished game, the way the play host does:
//
//   node dev_server.mjs drive            (samples/drive)
//   node dev_server.mjs /path/to/folder  (any folder with a game.json)
//   node dev_server.mjs drive --port 8123 --no-build
//
// It builds the runtime fresh from src/ into a temporary folder (`--no-build`
// takes the committed one), adds the sample's files and serves it on
// 127.0.0.1 with the play host's headers, so a policy violation shows here
// first. Stop it with Ctrl+C; the folder is removed.

import { createReadStream, existsSync, rmSync } from 'node:fs';
import { cp, mkdtemp, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { RUNTIME_DIR, buildRuntime } from './build.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));

/** docs/modules/game-engine.md, section 2. */
export const CONTENT_SECURITY_POLICY = "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; "
	+ "worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob: data:; "
	+ "connect-src 'self' blob: data:";

const FILE_NAME = /^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$/;
const MIME = {
	html: 'text/html; charset=utf-8',
	js: 'text/javascript; charset=utf-8',
	json: 'application/json',
	wasm: 'application/wasm',
	glb: 'model/gltf-binary',
	txt: 'text/plain; charset=utf-8',
	png: 'image/png',
	jpg: 'image/jpeg',
	webp: 'image/webp',
	mp3: 'audio/mpeg',
	ogg: 'audio/ogg',
	wav: 'audio/wav',
};

const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** index.html from the template, filled as the app's builder fills it. */
export function fillTemplate(template, manifest, engine) {
	const theme = manifest.theme || {};
	const values = {
		TITLE: escapeHtml(manifest.title || 'Game'),
		THEME_BACKGROUND: theme.background || '#0F0F0F',
		THEME_ACCENT: theme.accent || '#7F9B78',
		MODULEPRELOAD: ['engine.js', 'three.webgpu.js', 'three.core.js', 'three.tsl.js']
			.map((name) => `<link rel="modulepreload" href="./${name}">`).join('\n'),
		ENGINE_VERSION: engine,
	};
	return template.replace(/\{\{([A-Z_]+)\}\}/g, (_, name) => values[name]);
}

/** Put a complete build folder together in a new temporary directory; returns its path. */
export async function assemble(sample, { build = true } = {}) {
	const source = existsSync(path.join(HERE, 'samples', sample)) ? path.join(HERE, 'samples', sample) : path.resolve(sample);
	const manifest = JSON.parse(await readFile(path.join(source, 'game.json'), 'utf8'));
	const folder = await mkdtemp(path.join(os.tmpdir(), 'mixar-game-'));
	if (build) await buildRuntime({ outDir: folder });
	else await cp(RUNTIME_DIR, folder, { recursive: true });
	const { engine } = JSON.parse(await readFile(path.join(folder, 'runtime.json'), 'utf8'));
	const template = await readFile(path.join(folder, 'index.template.html'), 'utf8');
	await writeFile(path.join(folder, 'index.html'), fillTemplate(template, manifest, engine));
	await rm(path.join(folder, 'index.template.html'));
	await rm(path.join(folder, 'runtime.json'));
	for (const name of await readdir(source)) if (FILE_NAME.test(name)) await cp(path.join(source, name), path.join(folder, name));
	return folder;
}

export function serve(folder, port = 0) {
	const server = http.createServer(async (request, response) => {
		const name = decodeURIComponent(new URL(request.url, 'http://localhost').pathname.slice(1)) || 'index.html';
		const headers = {
			'Content-Security-Policy': CONTENT_SECURITY_POLICY,
			'X-Content-Type-Options': 'nosniff',
			'Referrer-Policy': 'no-referrer',
			'Cache-Control': 'no-cache',
		};
		const file = path.join(folder, name);
		const type = MIME[name.split('.').pop()];
		const info = FILE_NAME.test(name) && type ? await stat(file).catch(() => null) : null;
		if (!info || !info.isFile()) {
			response.writeHead(404, headers).end();
			return;
		}
		response.writeHead(200, { ...headers, 'Content-Type': type, 'Content-Length': info.size });
		if (request.method === 'HEAD') response.end();
		else createReadStream(file).pipe(response);
	});
	return new Promise((resolve) => server.listen(port, '127.0.0.1', () => resolve(server)));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	const args = process.argv.slice(2);
	const portAt = args.indexOf('--port');
	const port = portAt >= 0 ? Number(args.splice(portAt, 2)[1]) : 0;
	const build = !args.includes('--no-build');
	const sample = args.find((arg) => !arg.startsWith('--')) || 'drive';
	const folder = await assemble(sample, { build });
	const server = await serve(folder, port);
	console.log(`http://127.0.0.1:${server.address().port}/`);
	console.log(`serving ${folder}`);
	const stop = () => {
		rmSync(folder, { recursive: true, force: true });
		process.exit(0);
	};
	process.on('SIGINT', stop);
	process.on('SIGTERM', stop);
}
