// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

import { SceneSource, collectResources, prepareScene } from '../../src/core/loader.js';
import { mapNodeNames } from '../../src/core/node_map.js';

/** A one-triangle GLB with these nodes; `mesh: 0` is the triangle, `mesh: 1` is it twice (two primitives). */
function glb({ nodes, roots, extensions = {}, ...rest }) {
	const bin = Buffer.from(new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0]).buffer);
	const triangle = { attributes: { POSITION: 0 } };
	const json = {
		asset: { version: '2.0' }, scene: 0, scenes: [{ nodes: roots }], nodes,
		meshes: [{ name: 'Tri', primitives: [triangle] }, { name: 'Pair', primitives: [triangle, triangle] }],
		accessors: [{ bufferView: 0, componentType: 5126, count: 3, type: 'VEC3', min: [0, 0, 0], max: [1, 1, 0] }],
		bufferViews: [{ buffer: 0, byteLength: bin.length }], buffers: [{ byteLength: bin.length }],
		extensionsUsed: Object.keys(extensions), extensions, ...rest,
	};
	let text = Buffer.from(JSON.stringify(json));
	text = Buffer.concat([text, Buffer.alloc((4 - (text.length % 4)) % 4, 0x20)]);
	const head = Buffer.alloc(20);
	head.write('glTF', 0);
	[2, 28 + text.length + bin.length, text.length, 0x4e4f534a].forEach((value, i) => head.writeUInt32LE(value, 4 + 4 * i));
	const chunk = Buffer.alloc(8);
	chunk.writeUInt32LE(bin.length, 0);
	chunk.writeUInt32LE(0x004e4942, 4);
	const all = Buffer.concat([head, text, chunk, bin]);
	return all.buffer.slice(all.byteOffset, all.byteOffset + all.length);
}
const parse = (spec) => new GLTFLoader().parseAsync(glb(spec), '');

test('nodes are found by the name in the file, not by three\'s rewritten one', async () => {
	const gltf = await parse({
		roots: [0, 3, 4, 5],
		nodes: [
			{ name: 'Car Body.001', mesh: 1, children: [1, 2] },
			{ name: 'Wheel.FL', mesh: 0, translation: [1, 0, 0] },
			{ name: 'Wheel.FR', mesh: 0, translation: [-1, 0, 0] },
			{ name: 'WheelFL', mesh: 0 },
			{ name: 'Tri' },
			{ mesh: 0 },
		],
	});
	const { nodes } = prepareScene(gltf);
	assert.deepEqual([...nodes.keys()].sort(), ['Car Body.001', 'Tri', 'Wheel.FL', 'Wheel.FR', 'WheelFL']);
	assert.notEqual(nodes.get('Wheel.FL').name, 'Wheel.FL');
	assert.equal(nodes.get('Wheel.FL').position.x, 1);
	assert.equal(nodes.get('Wheel.FR').position.x, -1);
	assert.notEqual(nodes.get('Wheel.FL'), nodes.get('WheelFL'));
	// A mesh with two materials becomes a group; the name means the group, not one of its parts.
	assert.ok(nodes.get('Car Body.001').isGroup);
	assert.equal(nodes.get('Wheel.FL').parent, nodes.get('Car Body.001'));
	for (const object of nodes.values()) object.traverse((child) => child.isMesh && assert.ok(child.castShadow && child.receiveShadow));
});

test('an object wins over a bone of the same name', () => {
	const bone = { isObject3D: true };
	const object = { isObject3D: true };
	const only = { isObject3D: true };
	const json = { nodes: [{ name: 'Hand' }, { name: 'Hand' }, { name: 'Finger' }], skins: [{ joints: [0, 2] }] };
	const names = mapNodeNames(json, new Map([[bone, { nodes: 0 }], [object, { nodes: 1 }], [only, { nodes: 2 }], [{ isMaterial: true }, { materials: 0 }]]));
	assert.equal(names.get('Hand'), object);
	assert.equal(names.get('Finger'), only);
	assert.equal(mapNodeNames(null, new Map()).size, 0);
});

test('exported lights come back to Blender\'s scale and cast no shadow of their own', async () => {
	const lights = [{ type: 'directional', intensity: 3 * 683 }, { type: 'point', intensity: 683 }];
	const gltf = await parse({
		roots: [0, 1], extensions: { KHR_lights_punctual: { lights } },
		nodes: [0, 1].map((light) => ({ name: `L${light}`, extensions: { KHR_lights_punctual: { light } } })),
	});
	const found = prepareScene(gltf).lights;
	assert.deepEqual(found.map((light) => Math.round(light.intensity * 1000) / 1000).sort(), [1, 3]);
	assert.ok(found.every((light) => !light.castShadow));
});

test('the camera Blender was looking through comes first', async () => {
	const gltf = await parse({
		roots: [0, 1], cameras: [{ type: 'perspective', perspective: { yfov: 1, znear: 0.1 } }, { type: 'perspective', perspective: { yfov: 0.5, znear: 0.1 } }],
		nodes: [{ name: 'Side', camera: 0 }, { name: 'Main', camera: 1, extras: { mixar_active_camera: true } }],
	});
	const { cameras } = prepareScene(gltf);
	assert.equal(cameras.length, 2);
	assert.ok(Math.abs(cameras[0].fov - (0.5 * 180) / Math.PI) < 1e-6);
});

test('a game with no scene file loads nothing', async () => {
	const source = new SceneSource(null, 'http://127.0.0.1/');
	await source.fetch();
	const loaded = await source.instantiate();
	assert.equal(loaded.root, null);
	assert.equal(loaded.nodes.size, 0);
	assert.notEqual((await source.instantiate()).nodes, loaded.nodes);
});

test('what holds GPU memory is found once each, for a restart to free', async () => {
	const gltf = await parse({ roots: [0, 1], nodes: [{ name: 'A', mesh: 0 }, { name: 'B', mesh: 0 }] });
	const found = collectResources(gltf.scene);
	assert.equal([...found].filter((item) => item.isBufferGeometry).length, 1);
	assert.equal([...found].filter((item) => item.isMaterial).length, 1);
	assert.ok([...found].every((item) => typeof item.dispose === 'function'));
	assert.equal(collectResources(null).size, 0);
});
