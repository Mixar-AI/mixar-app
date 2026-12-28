// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { moverOffset } from '../../src/gameplay/motion.js';
import { PLAYER, enter, events, exit, makeGame, near, seconds, visit } from './fixtures.mjs';

const zone = (id, components, more = {}) => ({ id, components, ...more });
const at = (x, y, z) => ({ transform: { position: [x, y, z] } });

test('trigger: enter and exit lists, once, and who counts', async () => {
	const count = (name) => [{ do: 'add_var', name }];
	const game = await makeGame({
		entities: [
			PLAYER,
			{ id: 'Box', tags: ['crate'] },
			zone('Door', { trigger: { on_enter: count('in'), on_exit: count('out') } }),
			zone('Once', { trigger: { on_enter: count('once_in'), on_exit: count('once_out'), once: true } }),
			zone('Crates', { trigger: { on_enter: count('crates'), filter: 'crate' } }),
			zone('Any', { trigger: { on_enter: count('any'), filter: 'any', size: [2, 2, 2] } }),
		],
	});
	for (let i = 0; i < 2; i++) for (const id of ['Door', 'Once', 'Crates', 'Any']) visit(game, id);
	visit(game, 'Door', 'Box');
	visit(game, 'Crates', 'Box');
	visit(game, 'Any', 'Box');
	const { in: ins, out, once_in, once_out, crates, any } = game.vars.all();
	assert.deepEqual({ ins, out, once_in, once_out, crates, any }, { ins: 2, out: 2, once_in: 1, once_out: 1, crates: 1, any: 3 });
	// A second collider of the same visitor is not a second visit.
	enter(game, 'Door');
	enter(game, 'Door');
	assert.equal(game.vars.get('in'), 3);
	// The physics package tells the visitor's entity as well: that is not its own trigger.
	game.find('Door').events.emit('trigger_enter', { other: game.player, trigger: game.find('Any') });
	assert.equal(game.vars.get('in'), 3);
	assert.deepEqual(game.physics.sensors.at(-1), { id: 'Any', options: { shape: undefined, size: [2, 2, 2] } });
	assert.deepEqual(game.errors, []);
});

test('the player counts for "player" by the manifest\'s `player`, with no tag', async () => {
	const game = await makeGame({ player: 'Hero', entities: [{ id: 'Hero' }, zone('T', { trigger: { on_enter: [{ do: 'add_score' }] } })] });
	visit(game, 'T', 'Hero');
	assert.equal(game.vars.get('score'), 1);
});

test('collectible: score, sound, actions, and back after `respawn` seconds', async () => {
	const game = await makeGame({
		entities: [
			PLAYER,
			zone('Coin', { collectible: { value: 5, respawn: 2, on_collect: [{ do: 'message', text: 'Got it', seconds: 1 }] } }, at(3, 1, 0)),
			zone('Key', { collectible: { var: 'keys' } }),
		],
	});
	visit(game, 'Coin');
	assert.equal(game.vars.get('score'), 5);
	assert.equal(game.find('Coin').active, false);
	assert.deepEqual(game.systems.get('audio').played, ['pickup']);
	assert.equal(events(game, 'message')[0].text, 'Got it');
	assert.equal(events(game, 'collected')[0].by.id, 'Player');
	seconds(game, 1.9);
	assert.equal(game.find('Coin').active, false);
	seconds(game, 0.2);
	assert.equal(game.find('Coin').active, true);
	visit(game, 'Coin');
	assert.equal(game.vars.get('score'), 10);
	visit(game, 'Key');
	seconds(game, 5);
	assert.equal(game.vars.get('keys'), 1);
	assert.equal(game.find('Key').active, false);
	assert.equal(game.find('Key').snapshot().components.collectible.taken, true);
});

test('a collectible turns about the middle of its model, wherever the origin is', async () => {
	const game = await makeGame({ entities: [PLAYER, zone('Gem', { collectible: { bob: 0, spin: Math.PI } }, { primitive: { shape: 'box' }, ...at(1, 1, 1) })] }, { start: false });
	const { object3d } = game.find('Gem');
	object3d.geometry.translate(4, 0, 0);
	object3d.geometry.boundingBox = null;
	await game.find('Gem').get('collectible').init();
	game.start();
	for (let i = 0; i < 30; i++) game.frame(1 / 60);
	object3d.updateMatrixWorld(true);
	const middle = new THREE.Vector3(4, 0, 0).applyMatrix4(object3d.matrixWorld);
	assert.ok(middle.distanceTo(new THREE.Vector3(5, 1, 1)) < 1e-6, `middle at ${middle.toArray()}`);
	assert.ok(object3d.position.distanceTo(new THREE.Vector3(1, 1, 1)) > 1);
});

test('hazard and health: damage, again while inside, and nothing left loses', async () => {
	const game = await makeGame({
		entities: [{ ...PLAYER, components: { health: { max: 3 } } }, zone('Lava', { hazard: { on_hit: [{ do: 'add_var', name: 'burns' }] } })],
	});
	assert.equal(game.vars.get('health'), 3);
	enter(game, 'Lava');
	assert.equal(game.vars.get('health'), 2);
	exit(game, 'Lava');
	enter(game, 'Lava'); // bounced: the same hit
	assert.equal(game.vars.get('health'), 2);
	seconds(game, 1.1);
	assert.equal(game.vars.get('health'), 1);
	seconds(game, 1.1);
	assert.equal(game.vars.get('health'), 0);
	assert.equal(game.state, 'lost');
	assert.equal(game.vars.get('burns'), 3);
});

test('an enemy with health is destroyed at zero, and leaves the player\'s `health` alone', async () => {
	const game = await makeGame({ entities: [{ ...PLAYER, components: { health: { max: 5 } } }, { id: 'Slime', components: { health: { max: 2 } } }] });
	game.find('Slime').get('health').damage(1);
	assert.equal(game.vars.get('health'), 5);
	game.find('Slime').get('health').damage(1);
	assert.equal(game.find('Slime'), null);
	assert.equal(game.state, 'playing');
});

test('a "respawn" hazard, or any hazard without health, puts the player back', async () => {
	const game = await makeGame({ entities: [{ ...PLAYER, ...at(1, 0, 2) }, zone('Pit', { hazard: { damage: 'respawn' } })] });
	game.player.position.set(9, 0, 9);
	enter(game, 'Pit');
	assert.deepEqual(game.player.position.toArray(), [1, 0, 2]);
	assert.equal(events(game, 'respawn').length, 1);
	assert.equal(game.state, 'playing');
});

test('`respawn` when the player has no health left gives it back, and damage counts again', async () => {
	const onZero = {
		'the one it happened to': [{ do: 'respawn' }],
		self: [{ do: 'respawn', target: 'self' }, { do: 'add_var', name: 'deaths' }],
		player: [{ do: 'respawn', target: 'player' }],
	};
	for (const rules of [{}, { lives: 5 }]) {
		for (const [name, list] of Object.entries(onZero)) {
			const hero = { ...PLAYER, ...at(1, 0, 2), components: { health: { max: 2, on_zero: list } } };
			const game = await makeGame({ rules, entities: [hero, zone('Lava', { hazard: {} }, { ...at(0, 0, 9) })] });
			const health = game.player.get('health');
			for (let death = 1; death <= 3; death++) {
				game.player.position.set(0, 0, 9);
				enter(game, 'Lava');
				assert.deepEqual([health.value, game.vars.get('health')], [1, 1], name);
				seconds(game, 1.1);
				assert.deepEqual([health.value, game.vars.get('health'), events(game, 'respawn').length], [2, 2, death], `${name}: death ${death}`);
				assert.deepEqual(game.player.position.toArray(), [1, 0, 2]);
				assert.deepEqual(events(game, 'respawn').at(-1).entity.id, 'Player');
				exit(game, 'Lava');
				seconds(game, 1);
			}
			if (rules.lives) assert.equal(game.vars.get('lives'), 2, 'one life for each death');
			assert.deepEqual([game.state, game.errors], ['playing', []]);
		}
	}
});

test('a respawn fills an empty bar only, and one with no place to go back to as well', async () => {
	const game = await makeGame({ entities: [{ ...PLAYER, components: { health: { max: 3 } } }, { id: 'Statue', components: { health: { max: 2, on_zero: [{ do: 'message', text: 'crack' }] } } }] });
	game.player.get('health').damage(1);
	game.rules.respawn();
	assert.equal(game.player.get('health').value, 2, 'R is not a first aid kit');
	const statue = game.find('Statue').get('health');
	statue.damage(2);
	game.rules.respawn(game.find('Statue'));
	assert.equal(statue.value, 2);
});

test('two hazards that touch cost one life', async () => {
	for (const components of [{}, { health: { max: 1 } }]) {
		const game = await makeGame({ rules: { lives: 3 }, entities: [{ ...PLAYER, components }, zone('Saw', { hazard: {} }), zone('Spikes', { hazard: {} })] });
		seconds(game, 1);
		enter(game, 'Saw');
		enter(game, 'Spikes');
		assert.equal(game.vars.get('lives'), 2);
		game.step(1); // Spikes still thinks it has the player inside
		exit(game, 'Saw');
		exit(game, 'Spikes');
		seconds(game, 1);
		assert.deepEqual([game.vars.get('lives'), events(game, 'respawn').length], [2, 1]);
		enter(game, 'Spikes');
		assert.equal(game.vars.get('lives'), 1, 'the next time counts');
	}
});

test('a timer stands still while what its owner sits under is off, and goes when the owner does', async () => {
	const game = await makeGame({ entities: [{ id: 'Gate' }, { id: 'Coin', parent: 'Gate' }] });
	const [gate, coin] = [game.find('Gate'), game.find('Coin')];
	const timers = game.systems.get('gameplay');
	const rung = [];
	timers.after(1, () => rung.push('nobody'));
	timers.after(1, () => rung.push('coin'), coin);
	coin.setActive(false);
	gate.setActive(false);
	seconds(game, 2);
	assert.deepEqual(rung, ['nobody']);
	gate.setActive(true);
	seconds(game, 0.9);
	assert.deepEqual(rung, ['nobody']);
	seconds(game, 0.2);
	assert.deepEqual(rung, ['nobody', 'coin'], 'its own switch does not hold it');
	timers.after(1, () => rung.push('late'), coin);
	gate.destroy();
	seconds(game, 2);
	assert.deepEqual([rung.length, timers._timers.length], [2, 0]);
});

test('goal wins; its own list replaces that', async () => {
	const plain = await makeGame({ entities: [PLAYER, zone('End', { goal: {} })] });
	visit(plain, 'End');
	assert.equal(plain.state, 'won');
	const next = await makeGame({ entities: [PLAYER, zone('End', { goal: { on_reach: [{ do: 'message', text: 'Next' }] } })] });
	visit(next, 'End');
	assert.equal(next.state, 'playing');
	assert.equal(events(next, 'message').length, 1);
});

test('mover: where it is, and when, for each mode', () => {
	const points = [[0, 0, 0], [4, 0, 0], [4, 2, 0]].map((p) => new THREE.Vector3(...p));
	const where = (time, props) => moverOffset(points, { speed: 2, ...props }, time).toArray().map((v) => Math.round(v * 1000) / 1000);
	assert.deepEqual(where(1, {}), [2, 0, 0]);
	assert.deepEqual(where(2.5, {}), [4, 1, 0]);
	assert.deepEqual(where(3, { pause: 1 }), [4, 2, 0]);
	assert.deepEqual(where(3.9, { pause: 1 }), [4, 2, 0]);
	assert.deepEqual(where(4.5, { pause: 1 }), [4, 1, 0]);
	assert.deepEqual(where(7.5, { pause: 1 }), [0, 0, 0]);
	assert.deepEqual(where(9, { pause: 1 }), [2, 0, 0]);
	assert.deepEqual(where(99, { mode: 'once' }), [4, 2, 0]);
	const loop = where(3 + Math.sqrt(20) / 4, { mode: 'loop' });
	assert.deepEqual(loop, [2, 1, 0]);
});

test('mover and spinner work together, under a parent, and never on a static body', async () => {
	const game = await makeGame({
		entities: [
			{ id: 'Root', transform: { position: [10, 0, 0] } },
			{ id: 'Free', ...at(0, 1, 0), components: { mover: { to: [0, 0, 4] } } },
			{ id: 'Lift', parent: 'Root', ...at(0, 1, 0), components: { body: {}, mover: { to: [0, 4, 0] }, spinner: { speed: Math.PI / 2 } } },
			{ id: 'Fan', components: { spinner: { axis: [0, 0, 2], speed: 1 } } },
			{ id: 'Bad', components: { mover: {} } },
		],
	});
	seconds(game, 1);
	assert.ok(near(game.find('Free').position.z, 2));
	assert.equal(game.find('Lift').get('body').madeAs, 'kinematic');
	const lift = game.find('Lift');
	assert.ok(near(lift.position.y, 3) && near(lift.position.x, 0), String(lift.position.toArray()));
	assert.ok(near(lift.quaternion.y, Math.sin(Math.PI / 4)));
	assert.ok(near(game.find('Fan').quaternion.z, Math.sin(0.5)));
	assert.equal(game.errors.length, 1);
	assert.match(game.errors[0].message, /mover: needs/);
});

test('animation plays a clip on its own object, and says which clips there are', async () => {
	const clip = (name, node) => new THREE.AnimationClip(name, 1, [
		new THREE.NumberKeyframeTrack(`${node}.position[y]`, [0, 1], [0, 2]),
		new THREE.NumberKeyframeTrack('Elsewhere.position[y]', [0, 1], [0, 2]),
	]);
	const entities = [{ id: 'Gate', components: { animation: {} } }, { id: 'Odd', components: { animation: { clip: 'Nope' } } }];
	const game = await makeGame({ entities }, { start: false });
	game.platform.animations = [clip('Other', 'Elsewhere'), clip('Open', 'Gate')];
	for (const id of ['Gate', 'Odd']) game.find(id).get('animation').init();
	game.start();
	for (let i = 0; i < 5; i++) game.frame(0.1);
	assert.ok(near(game.find('Gate').position.y, 1, 1e-3), String(game.find('Gate').position.y));
	assert.equal(game.find('Gate').get('animation').snapshot().clip, 'Open');
	assert.match(game.errors[0].message, /no clip "Nope" \(the scene has: Other, Open\)/);
});

test('every action of the contract', async () => {
	const game = await makeGame({
		entities: [
			{ ...PLAYER, ...at(0, 0, 0) },
			{ id: 'Pad', ...at(5, 1, 5) },
			{ id: 'Wall' },
			{ id: 'Crate' },
			{ id: 'Holder', ...at(100, 0, 0) },
			{ id: 'Prefab', parent: 'Holder', active: false, components: { mover: { to: [0, 0, 1] } } },
			zone('Zone', { trigger: {} }),
		],
	});
	const seen = [];
	game.on('door', (event) => seen.push(event));
	const run = (action, context = { entity: game.find('Zone'), other: game.player }) => game.runActions([action], context);
	run({ do: 'add_score' });
	run({ do: 'add_score', value: 4 });
	run({ do: 'add_score', value: 2, var: 'gems' });
	run({ do: 'set_var', name: 'door', value: 'open' });
	run({ do: 'add_var', name: 'gems', value: -1 });
	assert.deepEqual([game.vars.get('score'), game.vars.get('gems'), game.vars.get('door')], [5, 1, 'open']);

	run({ do: 'teleport', to: 'Pad' });
	assert.deepEqual(game.player.position.toArray(), [5, 1, 5]);
	assert.equal(game.physics.teleports.at(-1).id, 'Player');
	run({ do: 'teleport', target: 'Crate', to: [1, 2, 3] });
	assert.deepEqual(game.find('Crate').position.toArray(), [1, 2, 3]);
	run({ do: 'respawn' });
	assert.deepEqual(game.player.position.toArray(), [0, 0, 0]);

	run({ do: 'message', text: 'Hi' });
	assert.deepEqual([events(game, 'message')[0].text, events(game, 'message')[0].seconds], ['Hi', 3]);
	run({ do: 'play_sound', name: 'click' });
	assert.ok(game.systems.get('audio').played.includes('click'));
	run({ do: 'set_active', target: 'Wall', active: false });
	assert.equal(game.find('Wall').active, false);
	run({ do: 'set_active', target: 'Wall' });
	assert.equal(game.find('Wall').active, true);
	run({ do: 'destroy', target: 'Wall' });
	assert.equal(game.find('Wall'), null);

	run({ do: 'spawn', source: 'Prefab', at: [3, 0, 0] });
	await new Promise((resolve) => setTimeout(resolve, 5));
	const copy = game.find('Prefab#1');
	assert.equal(copy.active, true);
	assert.equal(copy.object3d.visible, true);
	assert.deepEqual(copy.object3d.getWorldPosition(new THREE.Vector3()).toArray(), [3, 0, 0]);
	game.step(60);
	assert.ok(copy.position.z > 0.5, 'a copy of a switched-off prefab runs');

	run({ do: 'emit', event: 'door', data: { open: true } });
	assert.deepEqual([seen[0].open, seen[0].entity.id, seen[0].other.id], [true, 'Zone', 'Player']);
	run({ do: 'set_camera', mode: 'orbit' }); // no camera in a headless game: nothing happens
	run({ do: 'restart' });
	assert.equal(events(game, 'restart').length, 1);
	assert.deepEqual(game.errors, []);

	run({ do: 'destroy' }, {});
	run({ do: 'teleport', to: 'Nowhere' });
	run({ do: 'set_active', target: 'Ghost' });
	assert.equal(game.errors.length, 3);
	assert.ok(game.player);

	run({ do: 'win', message: 'Done' });
	assert.equal(game.state, 'won');
	assert.equal(events(game, 'state').at(-1).message, 'Done');
	const other = await makeGame({ entities: [PLAYER] });
	other.runActions([{ do: 'lose', message: 'No' }]);
	assert.equal(other.state, 'lost');
});

test('`self`, `player` and an id as targets', async () => {
	const game = await makeGame({
		entities: [PLAYER, { id: 'Cart' }, zone('Pad', { trigger: { filter: 'any', on_enter: [
			{ do: 'set_active', target: 'self', active: false }, { do: 'teleport', target: 'player', to: [1, 0, 0] }, { do: 'teleport', target: 'Cart', to: [2, 0, 0] },
		] } })],
	});
	enter(game, 'Pad', 'Cart');
	assert.equal(game.find('Pad').active, false);
	assert.equal(game.player.position.x, 1);
	assert.equal(game.find('Cart').position.x, 2);
});
