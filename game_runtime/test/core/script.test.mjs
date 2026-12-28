// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three/webgpu';

import { normalizeManifest } from '../../src/core/manifest.js';
import { installScript, preloadScripts, runGlobalScripts, scriptFiles } from '../../src/core/script.js';
import { Behaviour, Component, Game, Registry, defaultRegistry, registerComponent } from '../../src/index.js';

/** A game whose scripts are these modules: `{ 'script_a.js': { default: ... } }`. */
function make(modules, raw) {
	const registry = new Registry();
	installScript(registry);
	const { manifest } = normalizeManifest({ format: 'mixar.game/1', ...raw });
	const importScript = async (src) => {
		if (!(src in modules)) throw new Error(`no file ${src}`);
		return typeof modules[src] === 'function' ? modules[src]() : modules[src];
	};
	return new Game(manifest, { registry, headless: true, scene: new THREE.Scene(), platform: { importScript } });
}
const on = (id, ...files) => ({ id, components: { script: { files } } });

test('a behaviour gets its props, its entity and every hook in order', async () => {
	const calls = [];
	class Probe extends Behaviour {
		static defaults = { speed: 1, side: 'left' };
		async init() {
			await null;
			calls.push(`init ${this.entity.id} ${this.props.speed} ${this.props.side}`);
		}
		start() { calls.push('start'); }
		fixedUpdate() { calls.push('fixed'); }
		postPhysics() { calls.push('post'); }
		update() { calls.push('update'); }
		lateUpdate() { calls.push('late'); }
		snapshot() { return { n: calls.length }; }
		dispose() { calls.push('dispose'); }
	}
	const game = make({ 'script_probe.js': { default: Probe } }, {
		entities: [on('Door', { src: 'script_probe.js', props: { speed: 4 } })],
	});
	await game.init();
	assert.deepEqual(calls, ['init Door 4 left']);
	game.start();
	game.frame(1.01 / 120);
	assert.deepEqual(calls.slice(1), ['start', 'fixed', 'post', 'update', 'late']);
	assert.ok(game.find('Door').get('script').get('script_probe.js') instanceof Probe);
	assert.deepEqual(game.find('Door').snapshot().components.script, { 'script_probe.js': { n: 6 } });
	game.find('Door').destroy();
	assert.equal(calls.at(-1), 'dispose');
	assert.deepEqual(game.errors, []);
});

test('a script that cannot load, or throws, is one error and leaves the rest running', async () => {
	let good = 0;
	class Bad extends Behaviour { update() { throw new Error('boom'); } }
	class Good extends Behaviour { update() { good += 1; } }
	const game = make({
		'script_bad.js': { default: Bad },
		'script_good.js': { default: Good },
		'script_plain.js': { default: () => {} },
	}, {
		entities: [on('A', { src: 'script_missing.js' }, { src: 'script_plain.js' }, { src: 'script_bad.js' }, { src: 'script_good.js' })],
	});
	await game.init();
	assert.equal(game.errors.length, 2);
	assert.equal(game.errors[0].where, 'A.script(script_missing.js).init');
	assert.match(game.errors[1].message, /extends Behaviour/);
	game.start();
	game.frame(1 / 60);
	game.frame(1 / 60);
	assert.equal(good, 2);
	assert.equal(game.errors.length, 3);
	assert.equal(game.errors[2].where, 'A.script(script_bad.js).update');
});

test('collisions and triggers reach the scripts on both sides', async () => {
	const seen = [];
	class Listener extends Behaviour {
		onCollision({ other, impulse }) { seen.push([this.entity.id, 'hit', other.id, impulse]); }
		onTriggerEnter({ trigger, other }) { seen.push([this.entity.id, 'in', trigger.id, other.id]); }
		onTriggerExit({ trigger, other }) { seen.push([this.entity.id, 'out', trigger.id, other.id]); }
	}
	const file = { src: 'script_l.js' };
	const game = make({ 'script_l.js': { default: Listener } }, { entities: [on('Zone', file), on('Car', file), on('Far', file)] });
	await game.init();
	const zone = game.find('Zone');
	const car = game.find('Car');
	zone.emit('trigger_enter', { other: car }); // before play starts: nobody hears it
	game.start();
	zone.emit('trigger_enter', { other: car });
	zone.emit('trigger_exit', { other: car });
	car.emit('collision', { other: zone, impulse: 9 });
	assert.deepEqual(seen, [
		['Zone', 'in', 'Zone', 'Car'], ['Car', 'in', 'Zone', 'Zone'],
		['Zone', 'out', 'Zone', 'Car'], ['Car', 'out', 'Zone', 'Zone'],
		['Car', 'hit', 'Zone', 9],
	]);
	car.destroy();
	zone.emit('trigger_enter', { other: car });
	assert.equal(seen.length, 6);
	assert.deepEqual(game.errors, []);
});

test('an entity spawned in play starts its script after init, and one destroyed while loading never does', async () => {
	const calls = [];
	class Late extends Behaviour {
		async init() {
			await new Promise((resolve) => setTimeout(resolve, 5));
			calls.push(`init ${this.entity.id}`);
		}
		start() { calls.push(`start ${this.entity.id}`); }
		update() { calls.push(`update ${this.entity.id}`); }
		dispose() { calls.push(`dispose ${this.entity.id}`); }
	}
	const game = make({ 'script_late.js': { default: Late } }, { entities: [{ id: 'Seed' }] });
	await game.init();
	game.start();
	const def = (id) => on(id, { src: 'script_late.js' });
	game.createEntity(def('Kept'));
	game.createEntity(def('Gone')).destroy();
	game.frame(1 / 60);
	assert.deepEqual(calls, []);
	await new Promise((resolve) => setTimeout(resolve, 25));
	game.frame(1 / 60);
	assert.ok(!calls.some((call) => /start Gone|update Gone/.test(call)));
	assert.deepEqual(calls.filter((call) => call.endsWith('Kept')), ['init Kept', 'start Kept', 'update Kept']);
	assert.deepEqual(game.errors, []);
});

test('global scripts register components and actions for this game before it initialises', async () => {
	class Bobber extends Component {
		static type = 'bobber_test';
		init() { this.entity.position.y = this.props.y; }
	}
	class Shared extends Component { static type = 'shared_test'; }
	const modules = {
		'script_setup.js': { default: (game) => {
			game.registry.registerComponent(Bobber);
			game.registry.registerAction('ping_test', (g) => g.vars.set('pinged', 1));
			registerComponent(Shared); // the shorthand, called after this game copied the registry
		} },
		'script_broken.js': { default: async () => { throw new Error('nope'); } },
		'script_odd.js': {},
	};
	const game = make(modules, {
		scripts: ['script_broken.js', 'script_setup.js', 'script_odd.js'],
		entities: [{ id: 'Boat', components: { bobber_test: { y: 3 }, shared_test: {} } }],
	});
	try {
		await runGlobalScripts(game);
		await game.init();
		assert.equal(game.find('Boat').position.y, 3);
		assert.ok(game.find('Boat').has('shared_test'));
		game.runActions([{ do: 'ping_test' }]);
		assert.equal(game.vars.get('pinged'), 1);
		assert.deepEqual(game.errors.map((error) => error.where), ['script(script_broken.js)', 'script(script_odd.js)']);
	} finally {
		defaultRegistry.components.delete('shared_test');
	}
});

test('preloading asks for each file once and swallows failures', async () => {
	const { manifest } = normalizeManifest({
		format: 'mixar.game/1', scripts: ['script_g.js'],
		entities: [on('A', { src: 'script_x.js' }), on('B', { src: 'script_x.js' }, { src: 'script_y.js' })],
	});
	assert.deepEqual(scriptFiles(manifest), ['script_g.js', 'script_x.js', 'script_y.js']);
	const asked = [];
	await preloadScripts(manifest, async (src) => {
		asked.push(src);
		throw new Error('offline');
	});
	assert.equal(asked.length, 3);
});
