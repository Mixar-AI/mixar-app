// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { normalizeManifest } from '../../src/core/manifest.js';

const FORMAT = 'mixar.game/1';

test('an empty manifest gets every documented default and no complaint', () => {
	const { manifest, errors, warnings } = normalizeManifest({ format: FORMAT });
	assert.deepEqual(errors, []);
	assert.deepEqual(warnings, []);
	assert.equal(manifest.title, 'Untitled game');
	assert.equal(manifest.scene, null);
	assert.equal(manifest.player, null);
	assert.deepEqual(manifest.settings.physics, { hz: 120, gravity: [0, -9.81, 0] });
	assert.deepEqual(manifest.settings.render, {
		shadows: true, exposure: 1, tone_mapping: 'agx', bloom: 0, sky: 'auto', sky_color: '#87b5e5',
		sun: { elevation: 45, azimuth: 30, intensity: 3, color: '#fff4e0', auto: true },
		fog: null, environment_intensity: 1, quality: 'auto',
	});
	assert.equal(manifest.settings.audio.volume, 0.8);
	assert.deepEqual(manifest.rules, {
		mode: 'free', laps: 3, time_limit: 0, target_score: 0, lives: 0, fall_y: -30, countdown: 0, on_time_up: null, on_win: [], on_lose: [],
	});
	assert.deepEqual(manifest.screens, { title: true, pause: true });
	assert.deepEqual(manifest.input, { actions: {}, pointer: 'look' });
	assert.deepEqual(manifest.entities, []);
	assert.deepEqual(manifest.scripts, []);
});

test('it never throws, whatever it is given', () => {
	const cyclic = { format: FORMAT, entities: [{ id: 'A' }] };
	cyclic.settings = { physics: { hz: cyclic } };
	const junk = [
		undefined, null, 7, 'text', [], cyclic,
		{ format: FORMAT, entities: 'no', scripts: 3, settings: [], camera: 5, rules: null, hud: 'x', theme: 1, screens: [] },
		{ format: FORMAT, entities: [null, 4, {}, { id: 5 }, { id: 'a', components: 3, tags: 'x', transform: 9, primitive: [] }] },
		{ format: FORMAT, settings: { render: { sun: 4, fog: 'thick', exposure: NaN } } },
	];
	for (const raw of junk) {
		const { manifest, errors, warnings } = normalizeManifest(raw);
		assert.equal(manifest.format, FORMAT);
		assert.ok(Array.isArray(manifest.entities) && Array.isArray(errors) && Array.isArray(warnings));
		assert.ok(manifest.settings.render.sun);
	}
	assert.equal(normalizeManifest(null).errors.length, 1);
	assert.equal(normalizeManifest({ format: 'other/2' }).errors.length, 1);
});

test('an asked-for sun, the default sun and no sun are told apart', () => {
	const sun = (value) => normalizeManifest({ format: FORMAT, settings: { render: { sun: value } } }).manifest.settings.render.sun;
	assert.equal(sun(undefined).auto, true);
	assert.deepEqual(sun({ elevation: 10 }), { elevation: 10, azimuth: 30, intensity: 3, color: '#fff4e0', auto: false });
	assert.equal(sun({ elevation: 10, auto: true }).auto, true);
	assert.equal(sun(null), null);
	assert.equal(sun(false), null);
});

test('bad values fall back with a warning that names the field; unknown fields are kept', () => {
	const { manifest, errors, warnings } = normalizeManifest({
		format: FORMAT,
		extra: { kept: true },
		settings: { render: { tone_mapping: 'filmic', bloom: 'lots', sky_color: 'blue', exposure: 99 }, physics: { gravity: [0, -5] } },
		rules: { mode: 'race', laps: 2, respawn_after: 4 },
		hud: { speed: 'mph' },
	});
	assert.deepEqual(errors, []);
	assert.equal(warnings.length, 5);
	assert.ok(warnings.some((text) => text.startsWith('settings.render.tone_mapping')));
	assert.equal(manifest.settings.render.tone_mapping, 'agx');
	assert.equal(manifest.settings.render.exposure, 20);
	assert.deepEqual(manifest.settings.physics.gravity, [0, -9.81, 0]);
	assert.deepEqual(manifest.extra, { kept: true });
	assert.equal(manifest.rules.countdown, 3);
	assert.equal(manifest.rules.respawn_after, 4);
	assert.deepEqual(manifest.hud, { speed: 'mph' });
});

test('an unset camera mode and fov stay automatic, and what other packages read passes through', () => {
	const camera = (value) => normalizeManifest({ format: FORMAT, camera: value }).manifest.camera;
	assert.deepEqual(camera(undefined), { mode: null, target: null, fov: null });
	assert.deepEqual(camera({ mode: 'top_down', fov: 40, modes: ['chase'], far: 900, distance: 9 }), { mode: 'top_down', target: null, fov: 40, modes: ['chase'], far: 900, distance: 9 });
	const { hud, input, screens, rules } = normalizeManifest({
		format: FORMAT, hud: { timer: 'down', hint: false }, input: { touch: false }, screens: { win: false }, rules: { var: 'coins' },
	}).manifest;
	assert.deepEqual(hud, { timer: 'down', hint: false });
	assert.equal(input.touch, false);
	assert.deepEqual(screens, { win: false, title: true, pause: true });
	assert.equal(rules.var, 'coins');
});

test('fog is linear or exponential', () => {
	const fog = (value) => normalizeManifest({ format: FORMAT, settings: { render: { fog: value } } }).manifest.settings.render.fog;
	assert.deepEqual(fog({ color: '#ffffff', near: 10, far: 90 }), { color: '#ffffff', near: 10, far: 90 });
	assert.deepEqual(fog({ color: '#ffffff', density: 0.02 }), { color: '#ffffff', density: 0.02 });
	assert.ok(fog({ near: 80, far: 20 }).far > 80);
});

test('files stay inside the game folder', () => {
	const { manifest, errors } = normalizeManifest({
		format: FORMAT, scene: '../scene.glb', scripts: ['script_a.js', 'https://example.com/x.js', '/etc/x.js', 'a/b.js'],
	});
	assert.equal(manifest.scene, null);
	assert.deepEqual(manifest.scripts, ['script_a.js']);
	assert.equal(errors.length, 4);
});

test('`laps`: a time trial may have no last lap, a race may not', () => {
	const laps = (mode, value) => {
		const { manifest, errors, warnings } = normalizeManifest({ format: 'mixar.game/1', title: 'T', rules: { mode, laps: value } });
		assert.deepEqual(errors, []);
		return [manifest.rules.laps, warnings.length];
	};
	assert.deepEqual(laps('time_trial', 0), [0, 0]);
	assert.deepEqual(laps('race', 0), [1, 1]);
	assert.deepEqual([laps('time_trial', -2), laps('time_trial', undefined), laps('race', 5), laps('race', 5000)], [[0, 1], [3, 0], [5, 0], [999, 1]]);
});

test('entities: ids, sources, parents before children', () => {
	const { manifest, errors, warnings } = normalizeManifest({
		format: FORMAT,
		entities: [
			{ id: 'Wheel', parent: 'Car', primitive: { shape: 'cylinder' } },
			{ id: 'Car', tags: ['player', 'player', 3], components: { vehicle: {}, script: true, sound: null, body: 4 } },
			{ id: 'Car' },
			{ id: 'Rock', node: 'Rock.001', transform: { position: [1, 2, 3] } },
			{ id: 'Lost', parent: 'Nobody' },
			{ id: 'A', parent: 'B' },
			{ id: 'B', parent: 'A' },
			{ node: 'NoId' },
		],
	});
	const ids = manifest.entities.map((def) => def.id);
	assert.ok(ids.indexOf('Car') < ids.indexOf('Wheel'));
	assert.deepEqual([...ids].sort(), ['A', 'B', 'Car', 'Lost', 'Rock', 'Wheel']);
	const by = Object.fromEntries(manifest.entities.map((def) => [def.id, def]));
	assert.deepEqual(by.Car.tags, ['player']);
	assert.deepEqual(by.Car.components, { vehicle: {}, script: {} });
	assert.deepEqual(by.Wheel.transform, { position: [0, 0, 0], rotation: [0, 0, 0, 1], scale: [1, 1, 1] });
	assert.equal(by.Rock.transform, undefined);
	assert.equal(by.Lost.parent, undefined);
	assert.ok(!(by.A.parent && by.B.parent));
	assert.equal(manifest.player, 'Car');
	assert.equal(manifest.camera.target, 'Car');
	assert.equal(errors.length, 5); // body: 4, the second Car, Lost's parent, the A/B loop, the entity with no id
	assert.equal(warnings.length, 1);
});
