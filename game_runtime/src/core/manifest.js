// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { normalizeEntities } from './manifest_entities.js';
import { Issues, bool, choice, color, isObject, list, number, text, vector } from './manifest_values.js';
import { ENGINE_VERSION, MANIFEST_FORMAT } from './version.js';

/** A build folder is flat: every file a manifest names is a plain file name beside index.html. */
export const FILE_NAME = /^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$/;

const TONE_MAPPINGS = ['agx', 'aces', 'neutral', 'none'];
const SKIES = ['auto', 'procedural', 'color', 'none'];
const QUALITIES = ['auto', 'low', 'medium', 'high'];
const POINTERS = ['look', 'aim'];
const RULE_MODES = ['free', 'race', 'time_trial', 'collect', 'reach_goal', 'survive'];

/**
 * Turn whatever was in game.json into a manifest every package can read
 * without guarding: each documented field is present and has the right type.
 *
 *   const { manifest, errors, warnings } = normalizeManifest(raw);
 *
 * It never throws. `errors` are things that were dropped because they cannot
 * work (an entity without an id, a file outside the folder); `warnings` are
 * values that were replaced by their default. Both are plain strings that name
 * the field. Fields this file does not know are kept as they are.
 */
export function normalizeManifest(raw) {
	const issues = new Issues();
	let source = raw;
	if (!isObject(source)) {
		issues.error('game.json is not a JSON object');
		source = {};
	} else if (source.format !== MANIFEST_FORMAT) {
		issues.error(`format is ${JSON.stringify(source.format)}, this engine reads "${MANIFEST_FORMAT}"`);
	}

	const entities = normalizeEntities(source.entities, issues);
	const player = playerId(source.player, entities, issues);

	const manifest = {
		...source,
		format: MANIFEST_FORMAT,
		engine: text(source.engine, ENGINE_VERSION),
		title: text(source.title, 'Untitled game') || 'Untitled game',
		description: text(source.description, ''),
		scene: fileName(source.scene, 'scene', issues),
		player,
		settings: settings(source.settings, issues),
		camera: camera(source.camera, player, issues),
		input: input(source.input, issues),
		rules: rules(source.rules, issues),
		hud: section(source.hud, 'hud', issues),
		screens: screens(source.screens, issues),
		theme: theme(source.theme, issues),
		entities,
		scripts: list(source.scripts, 'scripts', issues)
			.map((name, i) => fileName(name, `scripts[${i}]`, issues))
			.filter(Boolean),
	};
	return { manifest, errors: issues.errors, warnings: issues.warnings };
}

/** A copy of an optional object section; anything else becomes `{}`. */
function section(value, where, issues) {
	if (value === undefined || value === null) return {};
	if (isObject(value)) return { ...value };
	issues.warn(`${where} must be an object`);
	return {};
}

function fileName(value, where, issues) {
	if (value === undefined || value === null || value === '') return null;
	if (typeof value === 'string' && FILE_NAME.test(value)) return value;
	issues.error(`${where}: ${JSON.stringify(value)} is not a file in the game's folder`);
	return null;
}

function playerId(value, entities, issues) {
	if (value !== undefined && value !== null && value !== '') {
		if (entities.some((def) => def.id === value)) return value;
		issues.warn(`player: no entity is called ${JSON.stringify(value)}`);
	}
	const tagged = entities.find((def) => def.tags.includes('player'));
	return tagged ? tagged.id : null;
}

function settings(value, issues) {
	const source = section(value, 'settings', issues);
	const physics = section(source.physics, 'settings.physics', issues);
	const audio = section(source.audio, 'settings.audio', issues);
	return {
		...source,
		physics: {
			...physics,
			hz: Math.round(number(physics.hz, 120, 'settings.physics.hz', issues, 30, 480)),
			gravity: vector(physics.gravity, 3, [0, -9.81, 0], 'settings.physics.gravity', issues),
		},
		render: render(source.render, issues),
		audio: { ...audio, volume: number(audio.volume, 0.8, 'settings.audio.volume', issues, 0, 1) },
	};
}

function render(value, issues) {
	const at = 'settings.render';
	const source = section(value, at, issues);
	return {
		...source,
		shadows: bool(source.shadows, true, `${at}.shadows`, issues),
		exposure: number(source.exposure, 1, `${at}.exposure`, issues, 0, 20),
		tone_mapping: choice(source.tone_mapping, TONE_MAPPINGS, 'agx', `${at}.tone_mapping`, issues),
		bloom: number(source.bloom, 0, `${at}.bloom`, issues, 0, 5),
		sky: choice(source.sky, SKIES, 'auto', `${at}.sky`, issues),
		sky_color: color(source.sky_color, '#87b5e5', `${at}.sky_color`, issues),
		sun: sun(source.sun, issues),
		fog: fog(source.fog, issues),
		environment_intensity: number(source.environment_intensity, 1, `${at}.environment_intensity`, issues, 0, 20),
		quality: choice(source.quality, QUALITIES, 'auto', `${at}.quality`, issues),
	};
}

/**
 * `auto: true` means the manifest did not ask for a sun: the renderer then
 * adds one only when the scene has no light of its own. `null` or `false` in
 * game.json means no sun at all.
 */
function sun(value, issues) {
	if (value === null || value === false) return null;
	const asked = isObject(value);
	if (value !== undefined && !asked) issues.warn('settings.render.sun must be an object or null');
	const source = asked ? value : {};
	return {
		...source,
		elevation: number(source.elevation, 45, 'settings.render.sun.elevation', issues, -90, 90),
		azimuth: number(source.azimuth, 30, 'settings.render.sun.azimuth', issues),
		intensity: number(source.intensity, 3, 'settings.render.sun.intensity', issues, 0, 100),
		color: color(source.color, '#fff4e0', 'settings.render.sun.color', issues),
		auto: asked ? source.auto === true : true,
	};
}

/** `{ color, near, far }` (linear) or `{ color, density }` (exponential), or null. */
function fog(value, issues) {
	if (value === undefined || value === null || value === false) return null;
	if (!isObject(value)) {
		issues.warn('settings.render.fog must be an object or null');
		return null;
	}
	const at = 'settings.render.fog';
	const tint = color(value.color, '#c8d6e5', `${at}.color`, issues);
	if (value.density !== undefined) {
		return { color: tint, density: number(value.density, 0.01, `${at}.density`, issues, 0, 1) };
	}
	const near = number(value.near, 50, `${at}.near`, issues, 0);
	return { color: tint, near, far: Math.max(number(value.far, near + 400, `${at}.far`, issues, 0), near + 0.01) };
}

/**
 * An unset `mode` or `fov` stays null, "automatic": the camera system picks
 * them once the game exists, when it can also see a player a script made.
 */
function camera(value, player, issues) {
	const source = section(value, 'camera', issues);
	const unset = source.fov === undefined || source.fov === null;
	return {
		...source,
		mode: text(source.mode, '') || null,
		target: text(source.target, player) || player,
		fov: unset ? null : number(source.fov, null, 'camera.fov', issues, 5, 150),
	};
}

function input(value, issues) {
	const source = section(value, 'input', issues);
	return {
		...source,
		actions: section(source.actions, 'input.actions', issues),
		pointer: choice(source.pointer, POINTERS, 'look', 'input.pointer', issues),
	};
}

function rules(value, issues) {
	const source = section(value, 'rules', issues);
	const mode = choice(source.mode, RULE_MODES, 'free', 'rules.mode', issues);
	const timed = mode === 'race' || mode === 'time_trial';
	return {
		...source,
		mode,
		// 0 is no limit: a time trial that goes on until its `time_limit`. A race has a last lap.
		laps: Math.round(number(source.laps, 3, 'rules.laps', issues, mode === 'race' ? 1 : 0, 999)),
		time_limit: number(source.time_limit, 0, 'rules.time_limit', issues, 0),
		target_score: number(source.target_score, 0, 'rules.target_score', issues, 0),
		lives: Math.round(number(source.lives, 0, 'rules.lives', issues, 0)),
		fall_y: number(source.fall_y, -30, 'rules.fall_y', issues),
		countdown: number(source.countdown, timed ? 3 : 0, 'rules.countdown', issues, 0, 60),
		on_time_up: choice(source.on_time_up, ['win', 'lose'], null, 'rules.on_time_up', issues),
		on_win: list(source.on_win, 'rules.on_win', issues),
		on_lose: list(source.on_lose, 'rules.on_lose', issues),
	};
}

function screens(value, issues) {
	const source = section(value, 'screens', issues);
	return {
		...source,
		title: bool(source.title, true, 'screens.title', issues),
		pause: bool(source.pause, true, 'screens.pause', issues),
	};
}

function theme(value, issues) {
	const source = section(value, 'theme', issues);
	return {
		...source,
		accent: color(source.accent, '#7F9B78', 'theme.accent', issues),
		background: color(source.background, '#0F0F0F', 'theme.background', issues),
		font: text(source.font, 'system-ui, sans-serif') || 'system-ui, sans-serif',
	};
}
