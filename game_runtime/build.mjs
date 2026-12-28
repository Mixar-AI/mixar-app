// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Builds the runtime directory that ships in the app, from this package's
// sources and the pinned node_modules:  npm run build
//
// The same input always gives the same bytes, and the output is committed.
// tests/game_engine/test_runtime_bundle.py fails when it is stale.

import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, readFile, readdir, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import * as esbuild from 'esbuild';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.dirname(HERE);
const MODULES = path.join(HERE, 'node_modules');
const THREE_DIR = path.join(MODULES, 'three');
const DRACO_DIR = path.join(THREE_DIR, 'examples/jsm/libs/draco/gltf');
export const TEMPLATE = path.join(HERE, 'template/index.template.html');
export const RUNTIME_DIR = path.join(REPO, 'src/scripts/mixar/modules/game_engine/runtime');

/** What index.html's import map serves; everything else is bundled into engine.js. */
const EXTERNAL = new Set(['three', 'three/webgpu', 'three/tsl', '@dimforge/rapier3d-compat']);

const BANNER = `/*!
 * Mixar game engine. Copyright (c) 2026 Adeveda Enterprises Private Limited. MIT License.
 * Includes three.js addons (MIT) and ported work; see THIRD-PARTY-NOTICES.txt.
 */`;

const COMMON = {
	bundle: true,
	format: 'esm',
	platform: 'browser',
	target: 'es2022',
	minify: true,
	write: false,
	charset: 'utf8',
	logLevel: 'silent',
	absWorkingDir: HERE,
};

const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');

async function listFiles(directory) {
	const found = [];
	for (const entry of await readdir(directory, { withFileTypes: true })) {
		const full = path.join(directory, entry.name);
		if (entry.isDirectory()) found.push(...(await listFiles(full)));
		else if (entry.isFile()) found.push(full);
	}
	return found;
}

const byName = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * One hash over what the runtime is built from: for each source file in name
 * order, its path relative to game_runtime, a NUL, its text with LF line ends
 * and a NUL. The Python test computes the same.
 */
export async function sourceHash() {
	const sources = (await listFiles(path.join(HERE, 'src'))).filter((file) => file.endsWith('.js'));
	const names = [...sources, TEMPLATE].map((file) => path.relative(HERE, file).split(path.sep).join('/')).sort(byName);
	const hash = createHash('sha256');
	for (const name of names) {
		const text = (await readFile(path.join(HERE, name), 'utf8')).replaceAll('\r\n', '\n');
		hash.update(`${name}\0${text}\0`);
	}
	return hash.digest('hex');
}

/** Leave exactly the import map's names as imports, and refuse any other package. */
const importMapNames = {
	name: 'import-map-names',
	setup(build) {
		build.onResolve({ filter: /^[^./]/ }, (args) => {
			if (args.kind === 'entry-point') return null;
			if (EXTERNAL.has(args.path)) return { path: args.path, external: true };
			if (args.path.startsWith('three/addons/')) return null;
			return { errors: [{ text: `"${args.path}" may not be imported by the runtime (see docs/modules/game-engine.md, section 1)` }] };
		});
	},
};

async function bundleEngine() {
	const result = await esbuild.build({
		...COMMON,
		entryPoints: [path.join(HERE, 'src/index.js')],
		plugins: [importMapNames],
		legalComments: 'inline',
		banner: { js: BANNER },
		metafile: true,
	});
	const [output] = Object.values(result.metafile.outputs);
	for (const { path: name, external } of output.imports) {
		if (external && !EXTERNAL.has(name)) throw new Error(`engine.js imports "${name}", which index.html does not map`);
	}
	return Buffer.from(result.outputFiles[0].contents);
}

/** Minify one vendor file as it is, keeping its imports and its licence banner. */
async function minifyVendor(file, banner = '') {
	const result = await esbuild.build({
		...COMMON,
		bundle: false,
		entryPoints: [file],
		legalComments: 'inline',
		...(banner ? { banner: { js: banner } } : {}),
	});
	return Buffer.from(result.outputFiles[0].contents);
}

async function version(name) {
	return JSON.parse(await readFile(path.join(MODULES, name, 'package.json'), 'utf8')).version;
}

/**
 * A file of this repository opens with SPDX lines about the file itself (the header check adds them to
 * any text file); players get the licence or the notice alone.
 */
const withoutSpdxLines = (text) => text.replace(/^(?:#(?: SPDX-.*)?\r?\n)+(?:\r?\n)?/, '');

// The notices file is generated, so it carries its own lines: written apart, or a scan would read them as this file's.
const NOTICES_SPDX = `# ${'SPDX-FileCopyright'}${'Text'}: 2026 Adeveda Enterprises Private Limited\n#\n`
	+ `# ${'SPDX-License-'}${'Identifier'}: MIT AND Apache-2.0\n\n`;

/** Licence and notice files of code ported into src/, wherever its owner put them under third_party/. */
async function portedNotices() {
	const root = path.join(HERE, 'third_party');
	if (!existsSync(root)) return [];
	const files = (await listFiles(root)).filter((file) => /^(LICENSE|LICENCE|NOTICE|CREDITS|COPYING)/i.test(path.basename(file)));
	const named = files.map((file) => [path.relative(root, file).split(path.sep).join('/'), file]).sort((a, b) => byName(a[0], b[0]));
	return Promise.all(named.map(async ([name, file]) => ({ title: `Ported work: ${name}${/NOTES/i.test(name) ? "\n(the original project's own notes; not everything it lists is in this engine)" : ''}`, text: withoutSpdxLines(await readFile(file, 'utf8')) })));
}

async function thirdPartyNotices(versions) {
	const apache = withoutSpdxLines(await readFile(path.join(REPO, 'LICENSES/Apache-2.0.txt'), 'utf8'));
	const sections = [
		{
			title: `three.js ${versions.three} (three.core.js, three.webgpu.js, three.tsl.js, and addons in engine.js)`,
			text: `https://github.com/mrdoob/three.js\n\n${await readFile(path.join(THREE_DIR, 'LICENSE'), 'utf8')}`,
		},
		{
			title: `Rapier ${versions.rapier} (rapier.js)`,
			text: 'https://github.com/dimforge/rapier.js\nCopyright Dimforge and the Rapier contributors.\n'
				+ 'Licensed under the Apache License, Version 2.0 (below). Minified; otherwise unchanged.',
		},
		{
			title: 'Draco (draco_wasm_wrapper.js, draco_decoder.wasm)',
			text: 'https://github.com/google/draco\nCopyright The Draco Authors.\n'
				+ 'Licensed under the Apache License, Version 2.0 (below). Unchanged, as distributed with three.js.',
		},
		...(await portedNotices()),
		{ title: 'Apache License, Version 2.0 (Rapier, Draco)', text: apache },
	];
	const line = '='.repeat(78);
	const intro = 'This game runs on the Mixar game engine, Copyright (c) 2026 Adeveda Enterprises\n'
		+ 'Private Limited, MIT License. The engine includes the work of others, listed here.\n';
	const body = sections.map(({ title, text }) => `${line}\n${title}\n${line}\n\n${text.replaceAll('\r\n', '\n').trim()}\n`).join('\n');
	return Buffer.from(`${NOTICES_SPDX}${intro}\n${body}`);
}

async function buildOnce() {
	const versions = { three: await version('three'), rapier: await version('@dimforge/rapier3d-compat') };
	const engine = (await import(pathToFileURL(path.join(HERE, 'src/core/version.js')).href)).ENGINE_VERSION;
	const rapierBanner = `/*! Rapier ${versions.rapier}, https://github.com/dimforge/rapier.js, Copyright Dimforge. Apache License 2.0. */`;
	const [engineJs, core, webgpu, tsl, rapier, dracoJs, dracoWasm, template, notices] = await Promise.all([
		bundleEngine(),
		minifyVendor(path.join(THREE_DIR, 'build/three.core.js')),
		minifyVendor(path.join(THREE_DIR, 'build/three.webgpu.js')),
		minifyVendor(path.join(THREE_DIR, 'build/three.tsl.js')),
		minifyVendor(path.join(MODULES, '@dimforge/rapier3d-compat/rapier.es.js'), rapierBanner),
		readFile(path.join(DRACO_DIR, 'draco_wasm_wrapper.js')),
		readFile(path.join(DRACO_DIR, 'draco_decoder.wasm')),
		readFile(TEMPLATE),
		thirdPartyNotices(versions),
	]);
	const files = {
		'THIRD-PARTY-NOTICES.txt': notices,
		'draco_decoder.wasm': dracoWasm,
		'draco_wasm_wrapper.js': dracoJs,
		'engine.js': engineJs,
		'index.template.html': template,
		'rapier.js': rapier,
		'three.core.js': core,
		'three.tsl.js': tsl,
		'three.webgpu.js': webgpu,
	};
	return { engine, versions, files };
}

/** Build into `outDir` (default: the directory that ships). Returns what runtime.json holds. */
export async function buildRuntime({ outDir = RUNTIME_DIR } = {}) {
	let hash = await sourceHash();
	let built = await buildOnce();
	// A source saved while esbuild ran would leave a bundle that does not match its hash.
	for (let attempt = 0; hash !== (await sourceHash()); attempt++) {
		if (attempt === 5) throw new Error('game_runtime/src keeps changing while it is being built');
		hash = await sourceHash();
		built = await buildOnce();
	}
	const { engine, versions, files } = built;
	const info = { engine, three: versions.three, rapier: versions.rapier, files: {}, source_hash: hash };
	for (const [name, bytes] of Object.entries(files)) info.files[name] = { bytes: bytes.length, sha256: sha256(bytes) };

	await mkdir(outDir, { recursive: true });
	const all = { ...files, 'runtime.json': Buffer.from(`${JSON.stringify(info, null, 2)}\n`) };
	for (const [name, bytes] of Object.entries(all)) {
		const target = path.join(outDir, name);
		const part = `${target}.part`;
		await writeFile(part, bytes);
		await rename(part, target);
	}
	// The directory is all generated: drop what an older build left.
	for (const name of await readdir(outDir)) if (!(name in all)) await rm(path.join(outDir, name), { recursive: true });
	return info;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	const info = await buildRuntime();
	const kb = (bytes) => `${(bytes / 1024).toFixed(1)} KB`;
	for (const [name, { bytes }] of Object.entries(info.files)) console.log(`${name.padEnd(26)} ${kb(bytes).padStart(10)}`);
	const total = Object.values(info.files).reduce((sum, { bytes }) => sum + bytes, 0);
	console.log(`${'total'.padEnd(26)} ${kb(total).padStart(10)}\nengine ${info.engine}, three ${info.three}, rapier ${info.rapier}`);
	console.log(`source ${info.source_hash}\n-> ${path.relative(REPO, RUNTIME_DIR)}`);
}
