// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: GPL-3.0-or-later

// Plays a manifest that the client's Python wrote, on the engine's own source, with no browser:
//   node play_build.mjs <game_runtime> <input.json>
// The input is, in glTF space:
//   { manifest, nodes: [{ name, parent, matrix, vertices, indices }], drive: { seconds, set },
//     scripts: { file: source }, clips: [{ name, node, times, positions }], watch: [entity id] }
// `watched` in the answer has, for each entity to watch, where it was and whether it was active, before and after the drive;
// `turned` how far each node of the file has turned by the end of it, in radians.
import { readFile, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [runtime, input] = process.argv.slice(2);
const load = (path) => import(pathToFileURL(join(runtime, path)).href);
const THREE = await load('node_modules/three/build/three.webgpu.js');
const { Game, defaultRegistry, normalizeManifest } = await load('src/index.js');
const { preloadScripts, runGlobalScripts } = await load('src/core/script.js');
const { manifest: raw, nodes: list, drive, scripts = {}, clips = [], watch = [] } = JSON.parse(await readFile(input, 'utf8'));

const { manifest, errors, warnings } = normalizeManifest(raw);
const nodes = new Map();
const scene = new THREE.Scene();
for (const { name, parent, matrix, vertices, indices } of list) {
	const geometry = new THREE.BufferGeometry();
	geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
	geometry.setIndex(indices);
	const object = vertices.length ? new THREE.Mesh(geometry, new THREE.MeshStandardMaterial()) : new THREE.Group();
	object.name = name;
	object.applyMatrix4(new THREE.Matrix4().set(...matrix));
	(parent ? nodes.get(parent) : scene).add(object);
	nodes.set(name, object);
}
const animations = clips.map(({ name, node, times, positions }) => new THREE.AnimationClip(name, -1, [new THREE.VectorKeyframeTrack(`${node}.position`, times, positions)]));
// A game's scripts import from 'mixar', which only a page's import map knows.
const engine = pathToFileURL(join(runtime, 'src/index.js')).href;
const importScript = async (file) => {
	if (!(file in scripts)) throw new Error(`the build has no ${file}`);
	const path = join(dirname(input), file.replace(/\.js$/, '.mjs'));
	await writeFile(path, scripts[file].replace(/(from\s*)(['"])mixar\2/g, `$1'${engine}'`));
	return import(pathToFileURL(path).href);
};
await preloadScripts(manifest, importScript);
const game = new Game(manifest, { registry: defaultRegistry, scene, headless: true, platform: { nodes, animations, importScript } });
const events = [];
for (const name of ['collected', 'checkpoint', 'lap', 'state', 'trigger_enter', 'respawn']) game.on(name, (event) => events.push([name, event.entity?.id ?? event.state ?? event.lap ?? null]));
await runGlobalScripts(game);
await game.init();
game.start();
const { player } = game;
if (!player) throw new Error(`No player: ${JSON.stringify([errors, game.errors])}`);
const where = () => player.object3d.getWorldPosition(new THREE.Vector3()).toArray();
game.step(120);
const look = () => watch.map((id) => {
	const entity = game.entities.get(id);
	return entity ? { at: entity.object3d.getWorldPosition(new THREE.Vector3()).toArray(), active: entity.active } : null;
});
const facings = () => new Map([...nodes].map(([name, object]) => [name, object.getWorldQuaternion(new THREE.Quaternion())]));
const start = where();
const before = look();
const faced = facings();
for (const [name, value] of Object.entries(drive.set)) game.input.setVirtual(name, value);
for (let i = Math.round(drive.seconds * 60); i > 0; i--) game.frame(1 / 60);
const up = new THREE.Vector3(0, 1, 0).applyQuaternion(player.object3d.getWorldQuaternion(new THREE.Quaternion()));
console.log(JSON.stringify({
	errors: [...errors, ...game.errors.map((e) => `${e.where}: ${e.message}`)], warnings, start, end: where(), up: up.y,
	turned: Object.fromEntries([...facings()].map(([name, q]) => [name, q.angleTo(faced.get(name))])),
	watched: Object.fromEntries(look().map((after, i) => [watch[i], [before[i], after]])),
	state: game.state, events, vars: game.vars.all(), snapshot: player.snapshot(),
}));
