// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { Component, Game, Registry, normalizeManifest } from '../../src/index.js';

/** Counts its steps, and says when it is set up, started and disposed of. */
class Ticker extends Component {
	static type = 'ticker';
	steps = 0;
	init() {
		this.game.told.push(`init ${this.entity.id}`);
	}
	start() {
		this.game.told.push(`start ${this.entity.id}`);
	}
	fixedUpdate() {
		this.steps += 1;
	}
	dispose() {
		this.game.told.push(`dispose ${this.entity.id}`);
	}
}
class Slow extends Component {
	static type = 'slow';
	static order = 5;
	async init() {
		await new Promise((resolve) => setTimeout(resolve, 5));
	}
	start() {
		this.game.told.push(`start slow ${this.entity.id}`);
	}
}

const TICK = { ticker: {} };

/** `nodes`: objects of a pretend GLB, by name, already in the tree they belong in. */
async function play(entities, { nodes = {}, prepare = null } = {}) {
	const registry = new Registry();
	registry.registerComponent(Ticker);
	registry.registerComponent(Slow);
	const scene = new THREE.Scene();
	for (const node of Object.values(nodes)) if (!node.parent) scene.add(node);
	const game = new Game({ format: 'mixar.game/1', entities }, { registry, headless: true, scene, platform: { nodes: new Map(Object.entries(nodes)) } });
	game.told = [];
	game.on('active_changed', ({ entity, active }) => game.told.push(`${active ? 'on' : 'off'} ${entity.id}`));
	game.on('entity_destroyed', ({ entity }) => game.told.push(`destroyed ${entity.id}`));
	prepare?.(game);
	await game.init();
	game.start();
	game.told.length = 0;
	return game;
}

const on = (game) => [...game.entities.values()].filter((entity) => entity.active).map((entity) => entity.id);
const steps = (game, id) => game.find(id).get('ticker').steps;
const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

/** Truck > (a plain object) > Arm > Claw, each of the three an entity, and a marker under the claw. */
function truck() {
	const nodes = { Truck: new THREE.Group(), Frame: new THREE.Group(), Arm: new THREE.Group(), Claw: new THREE.Group() };
	nodes.Truck.add(nodes.Frame);
	nodes.Frame.add(nodes.Arm);
	nodes.Arm.add(nodes.Claw);
	return nodes;
}
// Deepest first, as nothing orders the parts of a GLB.
const TRUCK = [
	{ id: 'Claw', node: 'Claw', components: TICK },
	{ id: 'Arm', node: 'Arm', components: TICK },
	{ id: 'Truck', node: 'Truck', components: TICK },
	{ id: 'Teeth', parent: 'Claw', components: TICK },
	{ id: 'Bystander', components: TICK },
];

test('switching an entity off takes everything under it along, three deep, and on brings it back', async () => {
	const game = await play(TRUCK, { nodes: truck() });
	game.step(2);
	game.find('Truck').setActive(false);
	assert.deepEqual(on(game), ['Bystander']);
	assert.deepEqual(game.told, ['off Truck', 'off Arm', 'off Claw', 'off Teeth'], 'one event each, from the top down');
	game.step(3);
	assert.deepEqual([steps(game, 'Truck'), steps(game, 'Teeth'), steps(game, 'Bystander')], [2, 2, 5], 'none of them runs');
	assert.equal(game.find('Claw').object3d.visible, true, 'three.js hides what is under a hidden object: nothing to undo');

	game.told.length = 0;
	game.find('Truck').setActive(false);
	assert.deepEqual(game.told, [], 'twice is once');
	game.find('Truck').setActive(true);
	assert.deepEqual(game.told, ['on Truck', 'on Arm', 'on Claw', 'on Teeth']);
	game.step(1);
	assert.equal(steps(game, 'Teeth'), 3);
	assert.deepEqual(game.errors, []);
});

test('only what went off with it comes back', async () => {
	const game = await play(TRUCK, { nodes: truck() });
	const [Truck, Arm, Claw, Teeth] = ['Truck', 'Arm', 'Claw', 'Teeth'].map((id) => game.find(id));
	Claw.setActive(false);
	Truck.setActive(false);
	Truck.setActive(true);
	assert.deepEqual([Truck.active, Arm.active, Claw.active, Teeth.active], [true, true, false, false], 'the claw was off already');
	assert.equal(Claw.object3d.visible, false);

	// Asked while the truck is off: it counts, once the truck is back.
	Truck.setActive(false);
	Claw.setActive(true);
	Arm.setActive(false);
	assert.deepEqual([Claw.active, Teeth.active], [false, false], 'nothing is on under a truck that is off');
	Truck.setActive(true);
	assert.deepEqual([Arm.active, Claw.active], [false, false]);
	Arm.setActive(true);
	assert.deepEqual([Arm.active, Claw.active, Teeth.active], [true, true, true]);
	assert.ok(Claw.object3d.visible && Arm.object3d.visible);
	assert.deepEqual(game.errors, []);
});

test('an entity that starts switched off has everything under it off from the start', async () => {
	const seen = [];
	const entities = structuredClone(TRUCK);
	entities.find((def) => def.id === 'Truck').active = false;
	const game = await play(entities, { nodes: truck(), prepare: (made) => made.on('active_changed', () => seen.push('told')) });
	assert.deepEqual(on(game), ['Bystander'], 'its parts were listed before it, the marker after');
	assert.deepEqual(seen, [], 'nobody is told of what was never on');
	game.step(2);
	assert.equal(steps(game, 'Claw') + steps(game, 'Teeth'), 0);
	game.find('Truck').setActive(true);
	assert.deepEqual(on(game).length, 5);
});

test('destroying an entity destroys everything under it', async () => {
	const game = await play(TRUCK, { nodes: truck() });
	const claw = game.find('Claw');
	const left = [];
	game.on('entity_destroyed', () => left.push(game.entities.size));
	game.find('Arm').destroy();
	assert.deepEqual([...game.entities.keys()], ['Truck', 'Bystander']);
	assert.deepEqual(game.told, ['dispose Teeth', 'dispose Claw', 'dispose Arm', 'destroyed Teeth', 'destroyed Claw', 'destroyed Arm'], 'deepest first');
	assert.deepEqual(left, [2, 2, 2], 'all are gone before anyone hears of the first');
	assert.ok(claw.destroyed && !claw.active);
	claw.setActive(true);
	claw.destroy();
	assert.equal(claw.active, false, 'gone for good');
	assert.equal(game.told.length, 6);
	assert.deepEqual(game.errors, []);
});

test('a listener may switch or destroy others of the family while it is being told', async () => {
	const game = await play(TRUCK, { nodes: truck() });
	const [Truck, Claw] = ['Truck', 'Claw'].map((id) => game.find(id));
	Truck.on('active_changed', ({ active }) => {
		if (!active) assert.equal(Claw.active, false, 'all are off before the first is told');
		if (!active) Claw.destroy();
	});
	Truck.setActive(false);
	assert.deepEqual(game.told.filter((line) => line.startsWith('off')), ['off Truck', 'off Arm'], 'the dead are not told');

	game.told.length = 0;
	const stop = game.on('active_changed', ({ entity, active }) => entity === Truck && active && Truck.setActive(false));
	Truck.setActive(true);
	stop();
	assert.deepEqual([Truck.active, game.find('Arm').active], [false, false], 'the last word counts');
	assert.ok(!game.told.includes('on Arm'), 'nobody is told what is no longer so');
	assert.deepEqual(game.errors, []);
});

test('an entity made while the game runs belongs to what it is put under', async () => {
	const game = await play([{ id: 'Gate', active: false }, { id: 'Coin', parent: 'Gate', components: TICK }]);
	const late = game.createEntity({ id: 'Late', parent: 'Gate', components: TICK });
	await settled();
	game.step(1);
	assert.deepEqual([late.active, steps(game, 'Late')], [false, 0]);
	game.find('Gate').setActive(true);
	game.step(1);
	assert.deepEqual([late.active, steps(game, 'Late')], [true, 1]);
});

test('a copy of something on a shelf of switched-off prefabs is put beside the shelf', async () => {
	const game = await play([
		{ id: 'Shelf', active: false, transform: { position: [10, 0, 0] } },
		{ id: 'Box', parent: 'Shelf', transform: { position: [0, 2, 0] } },
		{ id: 'Coin', parent: 'Box', transform: { position: [0, 0, 3] }, components: TICK },
		{ id: 'Wall', active: false, primitive: { shape: 'box', visible: false } },
	]);
	const coin = game.spawn('Coin');
	assert.equal(coin.active, true);
	assert.equal(coin.object3d.parent, game.scene);
	assert.deepEqual(coin.position.toArray(), [10, 2, 3], 'where the one on the shelf is');
	await settled();
	game.step(1);
	assert.equal(steps(game, coin.id), 1);

	const wall = game.spawn('Wall');
	assert.equal(wall.active, false, 'a copy of a prefab that is off itself is off');
	wall.setActive(true);
	assert.deepEqual([wall.active, wall.object3d.visible], [true, false], 'an invisible wall is there, and still invisible');
	assert.deepEqual(game.errors, []);
});

test('a copy has every entity its source has under it, each on its own', async () => {
	const game = await play([
		...TRUCK, { id: 'Lamp', parent: 'Arm', active: false, tags: ['lamp'], primitive: { shape: 'box', visible: true }, components: { ticker: {} } },
	], { nodes: truck() });
	const created = [];
	game.on('entity_created', ({ entity }) => created.push(`${entity.id} of ${game.entities.size}`));
	const before = game.entities.size;
	const one = game.spawn('Truck', { id: 'One', position: [5, 0, 0] });
	const two = game.spawn('Truck');
	assert.deepEqual([one.id, two.id], ['One', 'Truck#1']);
	const parts = ['Arm', 'Claw', 'Teeth', 'Lamp'];
	assert.deepEqual([...game.entities.keys()].slice(before), [one, two].flatMap(({ id }) => [id, ...parts.map((part) => `${id}/${part}`)]));
	assert.deepEqual(created.slice(0, 5), ['One', 'One/Arm', 'One/Claw', 'One/Teeth', 'One/Lamp'].map((id) => `${id} of ${before + 5}`), 'told of once all are there');

	for (const { id } of [one, two]) {
		for (const part of parts) {
			const [copy, source] = [game.find(`${id}/${part}`), game.find(part)];
			assert.notEqual(copy.object3d, source.object3d);
			assert.equal(game.entityOf(copy.object3d), copy);
			assert.notEqual(copy.def.components, source.def.components);
			assert.deepEqual([[...copy.tags], copy.object3d.visible, copy.active], [[...source.tags], source.object3d.visible, source.active], copy.id);
		}
		assert.equal(game.entityOf(game.find(`${id}/Teeth`).object3d.parent).id, `${id}/Claw`);
		assert.deepEqual([game.find(`${id}/Teeth`).def.parent, game.find(`${id}/Lamp`).def.parent], [`${id}/Claw`, `${id}/Arm`]);
	}
	await settled();
	assert.equal(game.told.filter((line) => line.startsWith('init')).length, 10);
	assert.equal(game.told.lastIndexOf('init Truck#1/Lamp') < game.told.indexOf('start One'), true, 'all are set up before the first is started');
	game.told.length = 0;

	// Off, on and gone are for the one it's said of, and what's under it.
	one.setActive(false);
	assert.deepEqual(game.told.splice(0), ['off One', 'off One/Arm', 'off One/Claw', 'off One/Teeth']);
	game.step(1);
	assert.deepEqual([steps(game, 'Teeth'), steps(game, 'One/Teeth'), steps(game, 'Truck#1/Teeth')], [1, 0, 1]);
	one.destroy();
	assert.deepEqual([...game.entities.keys()].filter((id) => id.startsWith('One')), []);
	assert.equal(game.entities.size, before + 5);
	game.step(1);
	assert.deepEqual([steps(game, 'Teeth'), steps(game, 'Truck#1/Teeth')], [2, 2]);
	assert.deepEqual(game.errors, []);
});

test('copies of a copy, of a part and of what has lost a part are named and made as they should be', async () => {
	const game = await play(TRUCK, { nodes: truck() });
	const under = (id) => [...game.entities.keys()].filter((name) => name.startsWith(`${id}/`)).map((name) => name.slice(id.length + 1));
	const again = game.spawn(game.spawn('Truck').id);
	assert.deepEqual([again.id, under(again.id)], ['Truck#1#2', ['Arm', 'Claw', 'Teeth']]);
	const arm = game.spawn('Arm', { id: 'Crane' });
	assert.equal(arm.object3d.parent, game.find('Arm').object3d.parent);
	assert.deepEqual(under('Crane'), ['Claw', 'Teeth']);
	// Now the truck has two arms, and the names of their parts would clash.
	const both = game.spawn('Truck', { id: 'Both' });
	assert.deepEqual(under('Both').sort(), ['Arm', 'Claw', 'Crane', 'Crane/Claw', 'Crane/Teeth', 'Teeth']);
	assert.equal(game.entityOf(game.find('Both/Crane/Teeth').object3d.parent).id, 'Both/Crane/Claw');
	both.destroy();

	game.createEntity({ id: 'Next/Teeth' });
	game.find('Arm').destroy();
	game.find('Crane/Claw').setActive(false);
	game.spawn('Truck', { id: 'Next' });
	assert.deepEqual(under('Next'), ['Teeth', 'Crane', 'Crane/Claw', 'Crane/Teeth'], 'the arm that is gone is not copied');
	assert.equal(game.find('Next/Crane/Teeth').active, true, 'a copy starts as its source did, not as it is now');

	// Teeth of its own beside something that has the name already.
	game.createEntity({ id: 'Jaw/Teeth' });
	game.spawn('Truck#1', { id: 'Jaw' });
	assert.deepEqual(under('Jaw'), ['Teeth', 'Arm', 'Claw', 'Teeth#2']);
	assert.deepEqual(game.errors, []);

	const [size, things] = [game.entities.size, game.scene.children.length];
	assert.equal(!!game.spawn('Truck', { id: 'Next' }), false);
	assert.deepEqual([game.entities.size, game.scene.children.length], [size, things], 'nothing is left behind');
	assert.deepEqual(game.errors.map(({ message }) => message), ['Two entities are called "Next"']);
});

test('a family made at once is set up in the order a game is, and a listener may take some of it away', async () => {
	class Frame extends Component {
		static type = 'frame';
		static order = -1;
		init() {
			this.game.told.push(`frame ${this.entity.id}`);
		}
	}
	const entities = [
		{ id: 'Kit', components: TICK },
		{ id: 'Bolt', parent: 'Kit', components: { ticker: {}, frame: {} } },
		{ id: 'Kit/Bolt', parent: 'Kit', components: TICK }, // Both would be `<copy>/Bolt`
		{ id: 'Nut', parent: 'Bolt', components: TICK },
	];
	const game = await play(entities, { prepare: (made) => made.registry.registerComponent(Frame) });
	game.spawn('Kit', { id: 'A' });
	await settled();
	const all = ['A', 'A/Bolt', 'A/Nut', 'A/Bolt#2'];
	assert.deepEqual(game.told.splice(0), ['frame A/Bolt', ...all.map((id) => `init ${id}`), ...all.map((id) => `start ${id}`)]);

	const created = [];
	game.on('entity_created', ({ entity }) => {
		created.push(entity.id);
		game.find('B/Bolt')?.destroy();
	});
	game.spawn('Kit', { id: 'B' });
	await settled();
	assert.deepEqual(created, ['B', 'B/Bolt#2'], 'nobody is told of what is gone');
	assert.deepEqual([...game.entities.keys()].slice(-2), ['B', 'B/Bolt#2']);
	assert.deepEqual(game.errors, []);
});

test('what a component makes while the game is set up is set up with it, once', async () => {
	class Maker extends Component {
		static type = 'maker';
		init() {
			this.game.told.push(`init ${this.entity.id}`);
			this.game.spawn('Truck', { id: 'Made' });
		}
	}
	const told = [];
	const game = await play([...TRUCK, { id: 'Factory', components: { maker: {} } }], {
		nodes: truck(),
		prepare: (made) => {
			made.registry.registerComponent(Maker);
			made.told = { push: (line) => told.push(line), set length(_n) {} };
		},
	});
	const made = ['Made', 'Made/Arm', 'Made/Claw', 'Made/Teeth'];
	assert.deepEqual(told.filter((line) => line.startsWith('init')), [...TRUCK.map(({ id }) => id), 'Factory', ...made].map((id) => `init ${id}`));
	assert.deepEqual(told.filter((line) => / Made/.test(line)), [...made.map((id) => `init ${id}`), ...made.map((id) => `start ${id}`)]);
	await settled();
	game.step(1);
	assert.deepEqual([told.filter((line) => /start Made/.test(line)).length, steps(game, 'Made/Teeth')], [4, 1]);
	assert.deepEqual(game.errors, []);
});

test('a game with no scene makes copies too', async () => {
	const game = new Game({ format: 'mixar.game/1', entities: [{ id: 'Shelf', active: false }, { id: 'Coin', parent: 'Shelf' }] }, { registry: new Registry(), headless: true });
	await game.init();
	assert.equal(game.spawn('Coin').id, 'Coin#1');
	assert.deepEqual(game.errors, []);
});

test('an entity destroyed before its components were set up is never set up', async () => {
	const game = await play([]);
	game.createEntity({ id: 'Brief', components: TICK }).destroy();
	const slow = game.createEntity({ id: 'Slow', components: { slow: {} } });
	await settled();
	slow.destroy();
	await new Promise((resolve) => setTimeout(resolve, 15));
	assert.deepEqual(game.told, ['dispose Brief', 'destroyed Brief', 'destroyed Slow'], 'no init, no start');
	assert.deepEqual(game.errors, []);
});

test('an entity whose parent is not there is one clear error, and the rest of the game loads', async () => {
	const game = await play([
		{ id: 'Early', parent: 'Late', components: TICK },
		{ id: 'Late', components: TICK },
		{ id: 'Gone', node: 'Not in the file' },
		{ id: 'Under', parent: 'Gone', components: TICK },
	]);
	assert.deepEqual([...game.entities.keys()], ['Late']);
	assert.deepEqual(game.errors.map(({ message }) => message), [
		'Entity "Early" is left out: its parent "Late" could not be made, or is listed after it',
		'Entity "Gone": nothing in the scene is called "Not in the file"',
		'Entity "Under" is left out: its parent "Gone" could not be made, or is listed after it',
	]);
	// A manifest on its way through the shell is put in order first.
	const { manifest, errors } = normalizeManifest({ format: 'mixar.game/1', title: 'T', entities: [{ id: 'Early', parent: 'Late' }, { id: 'Late' }] });
	assert.deepEqual([manifest.entities.map(({ id }) => id), errors], [['Late', 'Early'], []]);
});

test('a snapshot has places in the world, whatever an entity sits under', async () => {
	const quarter = [0, Math.SQRT1_2, 0, Math.SQRT1_2];
	const game = await play([
		{ id: 'Root', transform: { position: [10, 0, 0], rotation: quarter, scale: 2 }, components: TICK },
		{ id: 'Tip', parent: 'Root', transform: { position: [0, 1, 3] }, components: TICK },
	]);
	const tip = game.snapshot(['Tip']).entities[0];
	assert.deepEqual(tip.position, [16, 2, 0]);
	assert.deepEqual(tip.rotation, [0, 0.707, 0, 0.707]);
	assert.deepEqual(game.find('Tip').position.toArray(), [0, 1, 3], '`position` stays its own');
	for (const scale of [[1, -1, 1], [1, 1, -1], [-1, 1, 1]]) {
		const mirrored = await play([{ id: 'Mirrored', transform: { rotation: quarter, scale }, components: TICK }, { id: 'On', parent: 'Mirrored', components: TICK }]);
		for (const { rotation } of mirrored.snapshot().entities) assert.deepEqual(rotation, [0, 0.707, 0, 0.707], `the turn it was given, mirrored by ${scale}`);
	}
});

test('a game that is put away is quiet: nobody is told, whatever still listens', async () => {
	const game = await play(TRUCK, { nodes: truck() });
	const [Truck, Teeth] = [game.find('Truck'), game.find('Teeth')];
	const heard = [];
	for (const name of ['active_changed', 'entity_destroyed', 'left']) {
		game.on(name, () => heard.push(name));
		Teeth.on(name, () => heard.push(`own ${name}`));
	}
	Truck.get('ticker').dispose = () => Teeth.emit('left', {});
	game.dispose();
	assert.deepEqual([heard, game.entities.size, game.errors], [[], 0, []]);
});

test('what another component destroys while the game is set up or started is not set up or started', async () => {
	class Bomb extends Component {
		static type = 'bomb';
		static order = -10;
		init() {
			if (this.props.at === 'init') this.game.destroy(this.game.find('Arm'));
		}
		start() {
			if (this.props.at === 'start') this.game.destroy(this.game.find('Arm'));
		}
	}
	for (const at of ['init', 'start']) {
		const told = [];
		const game = await play([...TRUCK, { id: 'Bomb', components: { bomb: { at } } }], {
			nodes: truck(),
			prepare: (made) => {
				made.registry.registerComponent(Bomb);
				made.told = { push: (line) => told.push(line) };
			},
		});
		const of = (id) => told.filter((line) => line.split(' ')[1] === id);
		for (const id of ['Arm', 'Claw', 'Teeth']) assert.deepEqual(of(id), [...(at === 'start' ? [`init ${id}`] : []), `dispose ${id}`, `destroyed ${id}`], `${id}, destroyed in ${at}`);
		assert.deepEqual(of('Truck'), ['init Truck', 'start Truck']);
		assert.deepEqual(game.errors, []);
	}
});
