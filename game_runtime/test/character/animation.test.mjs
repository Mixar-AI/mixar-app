// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import test from 'node:test';

import * as THREE from 'three/webgpu';

import { LIMIT, near } from '../physics/helpers.mjs';
import { walk } from './helpers.mjs';

/** A person as an export brings one: a node with a moving part in it, 1.8 m tall. */
function person() {
	const root = new THREE.Group();
	root.name = 'Hero';
	const hips = new THREE.Mesh(new THREE.BoxGeometry(0.5, 1.8, 0.3), new THREE.MeshBasicMaterial());
	hips.name = 'Hips';
	root.add(hips);
	return root;
}

/** A second-long clip that lifts the hips by `lift` and, by `travel` metres, walks the model out of its own capsule. */
function clip(name, lift, travel = 0, node = 'Hips') {
	return new THREE.AnimationClip(name, 1, [new THREE.VectorKeyframeTrack(`${node}.position`, [0, 0.5, 1], [0, lift, 0, 0, lift, travel / 2, 0, lift, travel])]);
}

async function act(clips, props = {}, options = {}) {
	const set = await walk(props, { body: { id: 'Hero', node: 'Hero' }, nodes: new Map([['Hero', person()]]), animations: clips, ...options });
	const hips = set.entity.object3d.getObjectByName('Hips');
	/** Play on for `seconds` in frames, as a page does, and list the clips that led, in order. */
	const go = (seconds, controls = {}) => {
		const led = [];
		for (let i = 0; i < Math.round(seconds * 60); i++) {
			for (const name of ['move_x', 'move_y', 'jump', 'run']) set.game.input.setVirtual(name, controls[name] ?? 0);
			set.game.frame(1 / 60);
			const { playing } = set.character.animator;
			if (led.at(-1) !== playing) led.push(playing);
		}
		return led;
	};
	return { ...set, hips, go };
}

const FIVE = () => [clip('Armature|Idle_Loop', 0.1), clip('Trunk_Sway', 0.9), clip('Armature|WALK', 0.2), clip('RunFast', 0.3), clip('jump_start', 0.4), clip('Falling', 0.5)];

test('clips are found by the word in their names, whatever its case, and follow what it does', LIMIT, async () => {
	const { game, go } = await act(FIVE());
	assert.deepEqual(go(0.3), ['Armature|Idle_Loop']);
	assert.deepEqual(go(1, { move_y: 1 }), ['Armature|WALK']);
	assert.deepEqual(go(1, { move_y: 1, run: 1 }), ['Armature|WALK', 'RunFast'], 'and not "Trunk_Sway", which has "run" in it');
	assert.deepEqual(go(1.5), ['RunFast', 'Armature|WALK', 'Armature|Idle_Loop']);
	assert.deepEqual(go(1.5, { jump: 1 }), ['jump_start', 'Falling', 'Armature|Idle_Loop']);
	assert.deepEqual(game.physics.warnings, []);
	assert.deepEqual(game.errors, []);
});

test('one clip fades into the next', LIMIT, async () => {
	const { hips, go } = await act(FIVE());
	go(0.5);
	assert.ok(near(hips.position.y, 0.1, 1e-4), `idle holds the hips at ${hips.position.y}`);
	go(0.15, { move_y: 1 });
	assert.ok(hips.position.y > 0.11 && hips.position.y < 0.19, `half way: ${hips.position.y}`);
	go(0.5, { move_y: 1 });
	assert.ok(near(hips.position.y, 0.2, 1e-4), `walking holds them at ${hips.position.y}`);
});

test('`animations` names win, and a name that is not there is a warning, not a stop', LIMIT, async () => {
	const { game, go } = await act([...FIVE(), clip('Sneak', 0.6)], { animations: { walk: 'sneak', run: 'Sprint' } });
	go(0.3);
	assert.deepEqual(go(1, { move_y: 1 }), ['Sneak']);
	assert.deepEqual(go(1, { move_y: 1, run: 1 }), ['Sneak', 'RunFast']);
	assert.equal(game.physics.warnings.length, 1);
	assert.match(game.physics.warnings[0], /"Hero": there is no clip "Sprint"/);
});

test('a state with no clip borrows a near one, a walk stays in its capsule, and other models\' clips are left alone', LIMIT, async () => {
	const { hips, go, game } = await act([clip('Walk', 0.2, 3), clip('Idle', 0.7, 0, 'SomebodyElse')]);
	assert.deepEqual(go(0.3), [null], 'the only idle moves something else');
	assert.deepEqual(go(1.5, { move_y: 1, run: 1 }), ['Walk']);
	let furthest = 0;
	for (let i = 0; i < 90; i++) {
		go(1 / 60, { move_y: 1 });
		furthest = Math.max(furthest, Math.abs(hips.position.z));
	}
	assert.ok(furthest < 0.01, `the hips left it by ${furthest} m`);
	assert.deepEqual(game.errors, []);
});

test('with no clips, or none that fit, it still walks', LIMIT, async () => {
	for (const [clips, warnings] of [[[], 0], [[clip('Take 001', 0.5)], 1]]) {
		const { game, entity, character, go } = await act(clips);
		assert.deepEqual(go(1, { move_y: 1 }), [null]);
		assert.ok(entity.position.z > 3 && character.grounded);
		assert.equal(game.physics.warnings.length, warnings);
		assert.deepEqual(game.errors, []);
	}
});
