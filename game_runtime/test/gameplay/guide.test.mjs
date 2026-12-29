// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// An agent builds games from the guide topics `gameplay` and `rules`, so the
// defaults they state are compared with the source and what they show is run.

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { normalizeManifest } from '../../src/core/manifest.js';
import { ACTIONS } from '../../src/gameplay/actions.js';
import { Game, defaultRegistry } from '../../src/index.js';
import { RULE_DEFAULTS } from '../../src/rules/rules.js';
import { SOUNDS } from '../../src/audio/synth.js';

const read = (topic) => readFile(new URL(`../../../src/scripts/mixar/modules/game_engine/core/guide/${topic}.md`, import.meta.url), 'utf8');
const gameplay = await read('gameplay');
const rules = await read('rules');
const blocks = (text) => [...text.matchAll(/```json\n([\s\S]*?)```/g)].map((match) => JSON.parse(match[1]));
const tight = (text) => text.replace(/\s+/g, ' ').replace(/([[{,:]) /g, '$1').replace(/ ([\]}])/g, '$1');

const OURS = ['trigger', 'collectible', 'checkpoint', 'goal', 'hazard', 'health', 'spawn', 'mover', 'spinner', 'animation', 'sound'];
/** In the code but not for an agent: the schema does not know it, or a build cannot hold it. */
const LEFT_OUT = { checkpoint: ['filter'], sound: ['src'] };
const NAMED = { sound: ['name'], mover: ['to', 'path'] };

test('every component has its section, with every prop and its real default', () => {
	for (const type of OURS) {
		const { defaults } = defaultRegistry.components.get(type);
		const section = tight(gameplay.split(`### ${type}: `)[1].split(/\n##/)[0].split('```')[0]);
		for (const [prop, value] of Object.entries(defaults)) {
			if (LEFT_OUT[type]?.includes(prop)) assert.ok(!section.includes(`\`${prop}\``), `${type}.${prop}`);
			else if (NAMED[type]?.includes(prop)) assert.ok(section.includes(`\`${prop}\``), `${type}.${prop}`);
			else {
				const shown = tight(JSON.stringify(value));
				assert.ok([`\`${prop}\` ${shown}`, `\`${prop}\`,${shown}`, `\`${prop}\` \`${shown}\``].some((text) => section.includes(text)), `${type}.${prop} is ${shown}`);
			}
		}
	}
	for (const name of Object.keys(SOUNDS)) assert.ok(gameplay.includes(`\`${name}\``), name);
});

test('the rules table has every rule and its real default', () => {
	const { manifest } = normalizeManifest({ format: 'mixar.game/1', rules: { mode: 'race' } });
	const rows = Object.fromEntries([...rules.split('\n## ')[0].matchAll(/^\| (`[a-z_`, ]+`) \| ([^|]+) \|/gm)].flatMap(([, names, value]) => [...names.matchAll(/`(\w+)`/g)].map(([, name]) => [name, value])));
	for (const [name, value] of Object.entries(RULE_DEFAULTS)) {
		assert.deepEqual(JSON.parse(rows[name]), value, name);
		if (name in manifest.rules && name !== 'mode') assert.deepEqual(manifest.rules[name], value, `manifest ${name}`);
	}
	for (const mode of ['free', 'race', 'time_trial', 'collect', 'reach_goal', 'survive']) assert.ok(rules.includes(`| \`${mode}\` |`), mode);
	for (const patch of blocks(rules)) assert.deepEqual(normalizeManifest({ format: 'mixar.game/1', ...patch }).warnings, []);
});

const box = (id, position, more = {}) => ({ id, primitive: { shape: 'box', size: [1, 1, 1] }, transform: { position }, components: {}, ...more });

/** The engine with its real physics, no screen: the player and whatever the examples name. */
async function play(entities, more = {}) {
	const ground = { id: 'Ground', primitive: { shape: 'box', size: [200, 1, 200] }, transform: { position: [0, -0.5, 0] }, components: { body: {} } };
	const player = box('Hero', [0, 0.5, 0], { tags: ['player'], components: { body: { type: 'dynamic', lock_rotation: true } } });
	const { manifest, errors, warnings } = normalizeManifest({ format: 'mixar.game/1', entities: [ground, player, ...entities], ...more });
	assert.deepEqual([errors, warnings], [[], []]);
	const game = new Game(manifest, { headless: true, scene: new THREE.Scene() });
	await game.init();
	game.start();
	return game;
}

test('every component example is taken in and runs', async () => {
	const items = blocks(gameplay).flat();
	assert.deepEqual(new Set(items.flatMap(({ components }) => Object.keys(components)).filter((type) => type !== 'body')), new Set(OURS));
	for (const list of blocks(gameplay)) {
		const own = list.filter(({ object }) => object !== 'Hero').map(({ object, components }, index) => box(object, [20 + index * 5, 0.5, 20], { components }));
		const others = ['Plank', 'Door', 'Rival'].filter((id) => !own.some((entity) => entity.id === id)).map((id, index) => box(id, [-20 - index * 5, 0.5, 20], { components: { body: {} } }));
		const game = await play([...own, ...others]);
		game.step(240);
		assert.deepEqual(game.errors, [], JSON.stringify(list));
		game.dispose();
	}
});

test('a key opens the door, a lift carries, a patrol comes round, an enemy pays out', async () => {
	const example = (object) => blocks(gameplay).flat().find((item) => item.object === object).components;
	const game = await play([
		box('Key', [0, 0.5, 0], { components: example('Key') }),
		box('Door', [9, 0.5, 9], { components: { body: {} } }),
		box('Lift', [30, 0.5, 0], { components: example('Lift') }),
		box('Guard', [40, 0.5, 0], { components: example('Guard') }),
		box('Slime', [50, 0.5, 0], { components: { ...example('Slime'), body: { type: 'dynamic' } } }),
		box('Saw', [50, 0.5, 0], { components: { hazard: example('Saw').hazard } }),
	]);
	game.step(5);
	assert.equal(game.vars.get('keys'), 1);
	assert.equal(game.find('Door'), null);
	assert.equal(game.find('Slime'), null, 'two of damage is all it had');
	assert.equal(game.vars.get('score'), 50);
	game.step(120 * 3);
	assert.ok(Math.abs(game.find('Lift').position.y - 4.5) < 0.05, 'waiting at the top');
	const guard = game.find('Guard').position;
	assert.ok(guard.x > 45 && guard.z < 1, `on the first leg's way: ${guard.toArray()}`);
	assert.deepEqual(game.errors, []);
	game.dispose();
});

test('a bare respawn in `on_zero` is for the one at zero, not for what hit it', async () => {
	const [rival] = blocks(gameplay).flat().filter((item) => item.object === 'Rival' && item.components.health);
	const game = await play([box('Rival', [30, 0.5, 0], { components: { ...rival.components, body: { type: 'dynamic' } } }), box('Saw', [80, 0.5, 0], { components: { hazard: {} } })]);
	const back = [];
	game.on('respawn', ({ entity }) => back.push(entity.id));
	const health = game.find('Rival').get('health');
	health.damage(health.max, game.find('Saw'));
	assert.deepEqual([back, health.value, game.state], [['Rival'], 3, 'playing']);
	game.runActions([{ do: 'respawn' }], { entity: game.find('Saw'), other: game.player });
	assert.deepEqual(back, ['Rival', 'Hero'], 'anywhere else it is the visitor');
	game.dispose();
});

test('a copy brings what is under it, and `parent` is the copy it came with', async () => {
	assert.ok(gameplay.includes('`Saw#1/Teeth`') && gameplay.includes('| `"parent"` |'));
	const teeth = { id: 'Teeth', parent: 'Saw', transform: { position: [0, 1, 0] }, components: { hazard: { on_hit: [{ do: 'destroy', target: 'parent' }] } } };
	const game = await play([box('Saw', [40, 0.5, 0], { active: false }), teeth]);
	game.runActions([{ do: 'spawn', source: 'Saw', at: [60, 0.5, 0] }], { entity: null, other: game.player });
	await new Promise((resolve) => setTimeout(resolve, 2));
	const copy = game.find('Saw#1/Teeth');
	assert.ok(copy.active && copy.has('hazard') && !game.find('Teeth').active);
	game.runActions(copy.get('hazard').props.on_hit, { entity: copy, other: game.player });
	assert.deepEqual(game.errors, []);
	assert.deepEqual([game.find('Saw#1'), !!game.find('Saw')], [null, true]);
	game.runActions([{ do: 'destroy', target: 'parent' }], { entity: game.find('Saw'), other: game.player });
	assert.match(game.errors[0].message, /no entity above/);
	assert.ok(game.find('Saw') && game.player, 'nothing above it: an error, and nobody else pays');
	game.dispose();
});

test('every action is in the table, and each line of it runs', async () => {
	const lines = [...gameplay.matchAll(/^\| `(\{"do".*?\})` \|/gm)].map(([, json]) => JSON.parse(json));
	assert.deepEqual(lines.map((line) => line.do).sort(), Object.keys(ACTIONS).sort());
	for (const action of lines) {
		const game = await play([box('Roof', [5, 8, 5]), box('Wall', [9, 0.5, 9]), box('Drop', [12, 0.5, 0]), box('Crate', [15, 0.5, 0], { active: false })]);
		const context = { entity: game.find('Wall'), other: game.player };
		game.runActions([action], context);
		await new Promise((resolve) => setTimeout(resolve, 2));
		assert.deepEqual(game.errors, [], action.do);
		if (action.do === 'teleport') assert.ok(game.player.position.distanceTo(new THREE.Vector3(5, 8, 5)) < 1, String(game.player.position.toArray()));
		if (action.do === 'spawn') assert.ok(game.find('Crate#1').active && Math.abs(game.find('Crate#1').position.x - 12) < 1e-6);
		game.dispose();
	}
});

test('the worked conversion is right', () => {
	// Blender (x, y, z) -> [x, z, -y]
	const [x, y, z] = [0, -6, 2];
	assert.ok(gameplay.includes('`(0, -6, 2)`') && gameplay.includes(`"to": [${x}, ${z}, ${-y}]`));
});

test('a lava floor with a `body` holds a character up and hits it every second', async () => {
	assert.ok(gameplay.includes('Add `"body": {}` to a lava floor'));
	const lava = { id: 'Lava', primitive: { shape: 'box', size: [20, 1, 20] }, transform: { position: [60, 4, 0] }, components: { hazard: {}, body: {} } };
	const walker = { id: 'Walker', primitive: { shape: 'box', size: [0.6, 1.8, 0.6] }, transform: { position: [62, 5.5, 3] }, components: { character: { controls: 'none' }, health: { max: 9 } } };
	const game = await play([lava, walker]);
	game.step(120 * 4);
	const health = game.find('Walker').get('health').snapshot();
	assert.ok(Math.abs(game.find('Walker').position.y - 5.4) < 0.05, 'standing on it');
	assert.equal(health.value ?? health.health ?? health.current, 5, JSON.stringify(health));
	assert.deepEqual(game.errors, []);
	game.dispose();
});

test('a clip played backwards starts from its end, looped or not', async () => {
	const { manifest } = normalizeManifest({ format: 'mixar.game/1', entities: [box('Flag', [0, 0, 0], { components: { animation: { speed: -1, loop: false } } })] });
	const clip = new THREE.AnimationClip('Wave', 1, [new THREE.VectorKeyframeTrack('Flag.position', [0, 1], [0, 0, 0, 10, 0, 0])]);
	const game = new Game(manifest, { headless: true, scene: new THREE.Scene(), platform: { animations: [clip] } });
	await game.init();
	game.start();
	const { position } = game.find('Flag');
	for (let i = 0; i < 15; i++) game.frame(1 / 60);
	assert.ok(Math.abs(position.x - 7.5) < 0.2, String(position.x));
	for (let i = 0; i < 60; i++) game.frame(1 / 60);
	assert.equal(position.x, 0);
	game.dispose();
});

test('the last recipe of the rules topic: defeat all five', async () => {
	const patch = blocks(rules).at(-1);
	const enemy = JSON.parse(`{${/`("on_zero": .*?)`:/s.exec(rules)[1]}}`);
	const enemies = Array.from({ length: 5 }, (_, i) => box(`Enemy_${i}`, [10 + 3 * i, 0.5, 0], { components: { health: { max: 1, ...enemy } } }));
	const game = await play(enemies, patch);
	for (let i = 0; i < 5; i++) {
		assert.equal(game.state, 'playing');
		game.find(`Enemy_${i}`).get('health').damage(1);
	}
	assert.equal(game.state, 'won');
	game.dispose();
});
