// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import * as THREE from 'three/webgpu';

import { install as installGameplay } from '../../src/gameplay/index.js';
import { Registry } from '../../src/core/registry.js';
import { makeGame as headless } from '../gameplay/fixtures.mjs';
import { makeGame, makeView } from '../input/view.mjs';

let view;
before(() => (view = makeView()));
after(() => view.restore());

const movers = new Registry();
installGameplay(movers);
const Mover = movers.components.get('mover');

const near = (a, b, by = 1e-6) => assert.ok(Math.abs(a - b) <= by, `${a} is not ${b}`);
const box = (id, position, { size = [1, 1, 1], ...more } = {}) => ({ id, primitive: { shape: 'box', size }, transform: { position }, ...more });

/** A game seen from 10 m in front of the origin, looking along -Z, with a view twice as wide as high. */
async function make(entities, { scene = new THREE.Scene(), nodes = {} } = {}) {
	const eye = new THREE.PerspectiveCamera(60);
	eye.position.set(0, 0, 10);
	const game = await makeGame(view, { input: { pointer: 'aim' }, camera: { mode: 'fixed', node: 'Eye', fov: 60 }, entities },
		{ scene, components: [Mover], platform: { nodes: new Map(Object.entries({ Eye: eye, ...nodes })) } });
	assert.deepEqual(game.errors, []);
	game.frame(1 / 60);
	return game;
}
const idAt = (game, options) => game.camera.pick(options)?.entity.id ?? null;
/** Where in this view a point at depth z is. */
const inView = (x, y, z = 0) => {
	const high = Math.tan(Math.PI / 6) * (10 - z);
	return { x: x / (high * 2), y: y / high };
};

test('a ray goes from the eye through a place in the view; with no place, through the pointer', async () => {
	const game = await make([]);
	const middle = game.camera.ray(0, 0);
	assert.ok(middle.origin.isVector3 && middle.direction.isVector3);
	assert.ok(middle.origin.distanceTo(new THREE.Vector3(0, 0, 10)) < 1e-6);
	assert.ok(middle.direction.distanceTo(new THREE.Vector3(0, 0, -1)) < 1e-6);
	const corner = game.camera.ray(1, 1).direction;
	near(corner.length(), 1);
	near(corner.y / -corner.z, Math.tan(Math.PI / 6));
	near(corner.x / -corner.z, 2 * Math.tan(Math.PI / 6));
	view.at('pointermove', 1, 1);
	assert.ok(game.camera.ray().direction.distanceTo(corner) < 1e-6);
	game.input.setPointer(0, 0);
	assert.ok(game.camera.ray().direction.distanceTo(middle.direction) < 1e-6);
	assert.notEqual(game.camera.ray().origin, game.camera.ray().origin, 'the caller may keep it');
	game.dispose();
});

test('a pick is the nearest drawn entity under the pointer, with no physics body and no physics', async () => {
	const game = await make([box('Near', [0, 0, 2]), box('Far', [0, 0, -4], { size: [6, 6, 1] })]);
	assert.equal(game.physics, null);
	const hit = game.camera.pick();
	assert.equal(hit.entity, game.find('Near'));
	near(hit.distance, 7.5);
	assert.ok(hit.point.distanceTo(new THREE.Vector3(0, 0, 2.5)) < 1e-6);
	view.at('pointermove', inView(2, 0, -3.5).x, 0);
	assert.equal(idAt(game), 'Far');
	assert.equal(idAt(game, { x: 0, y: 0 }), 'Near');
	assert.equal(idAt(game, { x: 0.99, y: 0.99 }), null);
	assert.equal(idAt(game, { x: 0, y: 0, maxDistance: 7 }), null);
	assert.equal(idAt(game, { x: 0, y: 0, maxDistance: null }), 'Near');
	game.dispose();
});

test('tag and exclude look through what they rule out', async () => {
	const game = await make([
		box('Glass', [0, 0, 4]), box('Duck_1', [0, 0, 2], { tags: ['target'] }), box('Duck_2', [0, 0, 0], { tags: ['target'] }), box('Wall', [0, 0, -4], { size: [6, 6, 1] }),
	]);
	assert.equal(idAt(game), 'Glass');
	assert.equal(idAt(game, { tag: 'target' }), 'Duck_1');
	assert.equal(idAt(game, { tag: 'nothing' }), null);
	assert.equal(idAt(game, { exclude: game.find('Glass') }), 'Duck_1');
	assert.equal(idAt(game, { exclude: [game.find('Glass'), 'Duck_1', null] }), 'Duck_2');
	assert.equal(idAt(game, { tag: 'target', exclude: game.find('Duck_1') }), 'Duck_2');
	game.dispose();
});

test('a target is where it is now: moved by a script since the last frame, or carried by a mover', async () => {
	const game = await make([
		box('Duck', [0, 0, 0]),
		box('Boat', [-4, 2, 0], { components: { mover: { to: [8, 0, 0], speed: 2 } } }),
	]);
	const duck = game.find('Duck');
	duck.position.x = 3;
	assert.equal(idAt(game, { x: 0, y: 0 }), null);
	assert.equal(idAt(game, inView(3, 0)), 'Duck');
	const seen = [];
	for (let i = 0; i < 4; i++) {
		for (let k = 0; k < 60; k++) game.frame(1 / 60);
		const { x, y } = game.camera.project(game.find('Boat'));
		assert.equal(idAt(game, { x, y }), 'Boat');
		seen.push(x);
	}
	assert.ok(Math.max(...seen) - Math.min(...seen) > 0.2, `it moved: ${seen}`);
	assert.deepEqual(game.errors, []);
	game.dispose();
});

test('what is switched off, destroyed, invisible or nobody\'s is not there', async () => {
	const scene = new THREE.Scene();
	const scenery = new THREE.Mesh(new THREE.BoxGeometry(2, 2, 1), new THREE.MeshBasicMaterial());
	scenery.position.z = 7;
	scene.add(scenery);
	const game = await make([
		box('Off', [0, 0, 5], { active: false }), box('Ghost', [0, 0, 4], { primitive: { shape: 'box', size: [1, 1, 1], visible: false } }),
		box('Duck', [0, 0, 2]), box('Back', [0, 0, -2]),
	], { scene });
	assert.equal(idAt(game), 'Duck');
	const duck = game.find('Duck');
	duck.setActive(false);
	assert.equal(idAt(game), 'Back');
	duck.setActive(true);
	assert.equal(idAt(game), 'Duck');
	duck.object3d.traverse((object) => {
		if (object.material) object.material.visible = false;
	});
	assert.equal(idAt(game), 'Back');
	game.find('Back').destroy();
	assert.equal(idAt(game), null);
	game.dispose();
});

test('a mesh under an entity is that entity, unless one of its own is nearer', async () => {
	const scene = new THREE.Scene();
	const duck = new THREE.Group();
	const body = new THREE.Group();
	const mesh = (x) => {
		const part = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshBasicMaterial());
		part.position.x = x;
		return part;
	};
	const hat = mesh(3);
	body.add(mesh(0));
	duck.add(body, hat);
	scene.add(duck);
	const nodes = { Duck: duck, Hat: hat };
	const game = await make([{ id: 'Duck', node: 'Duck', tags: ['target'] }, { id: 'Hat', node: 'Hat' }], { scene, nodes });
	assert.equal(idAt(game, inView(0, 0)), 'Duck');
	assert.equal(idAt(game, inView(3, 0)), 'Hat');
	assert.equal(idAt(game, { ...inView(3, 0), tag: 'target' }), null);
	// The hat is a thing of its own, so the duck's middle is the duck's.
	near(game.camera.project(game.find('Duck')).x, 0);
	game.find('Duck').setActive(false);
	assert.equal(idAt(game, inView(3, 0)), null, 'what sits under it went with it');
	game.dispose();
});

test('project: the middle of what is drawn, wherever the origin is, in the pointer\'s own terms', async () => {
	const scene = new THREE.Scene();
	const sign = new THREE.Group();
	const board = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 0.1), new THREE.MeshBasicMaterial());
	board.position.y = 3; // its origin is at its foot
	sign.add(board);
	scene.add(sign);
	const game = await make([{ id: 'Sign', node: 'Sign' }, { id: 'Empty', transform: { position: [1, 0, 0] } }, box('Behind', [2, 0, 20])], { scene, nodes: { Sign: sign } });
	const { camera } = game;
	const at = camera.project(game.find('Sign'));
	near(at.y, inView(0, 3).y);
	assert.equal(at.visible, true);
	assert.equal(idAt(game, at), 'Sign');
	near(camera.project(game.find('Empty')).x, inView(1, 0).x);
	const point = new THREE.Vector3(2, -1, 0);
	near(camera.project(point).x, inView(2, -1).x);
	near(camera.project([2, -1, 0]).y, inView(2, -1).y);
	assert.deepEqual(point.toArray(), [2, -1, 0], 'the caller\'s own vector stays as it was');
	assert.equal(camera.project([100, 0, 0]).visible, false);
	const behind = camera.project(game.find('Behind'));
	assert.ok(!behind.visible && behind.x > 0, 'behind the eye, and to the right');
	assert.equal(camera.project([0, 0, 10]).visible, false);
	game.find('Sign').setActive(false);
	assert.equal(camera.project(game.find('Sign')).visible, false);
	for (const nothing of [null, undefined, 'Sign']) assert.deepEqual(camera.project(nothing), { x: 0, y: 0, visible: false });
	game.dispose();
});

/** A post of two bones, a metre each, that bends in the middle. */
function post() {
	const geometry = new THREE.BoxGeometry(0.4, 2, 0.4, 1, 8, 1).translate(0, 1, 0);
	const count = geometry.attributes.position.count;
	const index = new Uint16Array(count * 4);
	const weight = new Float32Array(count * 4);
	for (let i = 0; i < count; i++) {
		index[i * 4] = geometry.attributes.position.getY(i) > 1 ? 1 : 0;
		weight[i * 4] = 1;
	}
	geometry.setAttribute('skinIndex', new THREE.BufferAttribute(index, 4));
	geometry.setAttribute('skinWeight', new THREE.BufferAttribute(weight, 4));
	const mesh = new THREE.SkinnedMesh(geometry, new THREE.MeshBasicMaterial());
	const low = new THREE.Bone();
	const high = new THREE.Bone();
	high.position.y = 1;
	low.add(high);
	mesh.add(low);
	mesh.bind(new THREE.Skeleton([low, high]));
	return { mesh, low, high };
}

test('an animated character is hit where its pose has it, and its own bounds are left alone', async () => {
	const scene = new THREE.Scene();
	const { mesh, low } = post();
	scene.add(mesh);
	const game = await make([{ id: 'Post', node: 'Post' }], { scene, nodes: { Post: mesh } });
	const top = inView(0, 1.8, 0.2);
	const side = inView(-1.8, 0, 0.2);
	assert.deepEqual([idAt(game, top), idAt(game, side)], ['Post', null]);
	mesh.computeBoundingSphere();
	mesh.computeBoundingBox();
	const { boundingSphere, boundingBox } = mesh;
	low.rotation.z = Math.PI / 2; // it falls over to the left
	assert.deepEqual([idAt(game, top), idAt(game, side)], [null, 'Post']);
	assert.ok(mesh.boundingSphere === boundingSphere && mesh.boundingBox === boundingBox);
	const at = game.camera.project(game.find('Post'));
	near(at.x, inView(-1, 0).x, 0.01);
	assert.equal(idAt(game, at), 'Post');
	game.dispose();
});

test('a playtest sees the last pick; with no screen there is no camera to ask', async () => {
	const game = await make([box('Duck', [0, 0, 0])]);
	assert.equal('pick' in game.camera.snapshot(), false);
	game.camera.pick();
	const { pick } = game.camera.snapshot();
	assert.deepEqual([pick.entity, pick.distance, pick.x, pick.y], ['Duck', 9.5, 0, 0]);
	game.camera.pick({ x: 0.9, y: 0.9 });
	assert.deepEqual([game.camera.snapshot().pick.entity, game.camera.snapshot().pick.distance], [null, null]);
	game.dispose();
	const quiet = await headless({ entities: [] });
	assert.equal(quiet.camera, null);
	assert.ok(quiet.input.pointer);
});
