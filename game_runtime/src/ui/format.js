// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// What the HUD and the screens say, as plain functions: no DOM here.

const SPEEDS = { kmh: { factor: 3.6, label: 'km/h' }, mph: { factor: 2.2369, label: 'mph' }, ms: { factor: 1, label: 'm/s' } };

/** 83.456 -> "1:23.45". `places`: digits after the point (cut, not rounded: a clock never shows a time it hasn't reached). */
export function formatTime(seconds, places = 2) {
	const scale = 10 ** places;
	const total = Math.floor(Math.max(0, seconds || 0) * scale + 1e-6);
	const minutes = Math.floor(total / (60 * scale));
	const rest = Math.floor((total % (60 * scale)) / scale);
	const text = `${minutes}:${String(rest).padStart(2, '0')}`;
	return places ? `${text}.${String(total % scale).padStart(places, '0')}` : text;
}

/** A countdown shows whole seconds, rounded up, so that 0 means over; the last ten get a tenth. */
export function formatTimeLeft(seconds) {
	return seconds > 0 && seconds < 10 ? formatTime(Math.ceil(seconds * 10 - 1e-6) / 10, 1) : formatTime(Math.ceil(seconds - 1e-6), 0);
}

export function formatSpeed(metresPerSecond, unit = 'kmh') {
	const { factor, label } = SPEEDS[unit] || SPEEDS.kmh;
	return { value: String(Math.round(Math.abs(metresPerSecond || 0) * factor)), label };
}

export const formatGear = (gear) => (gear === undefined || gear === null ? '' : gear < 0 ? 'R' : gear === 0 ? 'N' : String(gear));

export function formatDistance(metres) {
	return metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres / 5) * 5} m`;
}

/** A number as a player reads it; anything else as it is. */
export function formatValue(value) {
	if (typeof value !== 'number' || !Number.isFinite(value)) return value === null || value === undefined ? '' : String(value);
	return (Math.round(value * 10) / 10).toLocaleString('en-US');
}

/** "best_lap" -> "Best lap" */
export function labelOf(name) {
	const text = String(name).replace(/[_-]+/g, ' ').trim();
	return text.charAt(0).toUpperCase() + text.slice(1);
}

const KEYS = {
	ArrowUp: 'Up', ArrowDown: 'Down', ArrowLeft: 'Left', ArrowRight: 'Right', ShiftLeft: 'Shift', ShiftRight: 'Shift', ControlLeft: 'Ctrl', ControlRight: 'Ctrl',
	Escape: 'Esc', Mouse0: 'Click', Mouse1: 'Middle click', Mouse2: 'Right click',
};

/** The name on the key: "KeyW" -> "W". */
export function keyLabel(code) {
	return KEYS[code] || String(code).replace(/^(Key|Digit|Numpad)/, '');
}

/** As everyone says it. */
const WASD = ['W', 'A', 'S', 'D'];

/** The first key of each direction of some actions, with no repeats: ['W', 'S', 'A', 'D']. */
export function keysFor(input, names) {
	const labels = [];
	for (const name of names) for (const { keys } of input.keysOf(name)) labels.push(keyLabel(keys[0]));
	const each = [...new Set(labels)];
	return WASD.every((key) => each.includes(key)) ? [...WASD, ...each.filter((key) => !WASD.includes(key))] : each;
}

const CONTROLS = {
	vehicle: [[['throttle', 'brake'], 'Drive'], [['steer'], 'Steer'], [['handbrake'], 'Handbrake'], [['reset'], 'Reset'], [['camera'], 'Change view']],
	character: [[['move_y', 'move_x'], 'Move'], ['Mouse', 'Look'], [['jump'], 'Jump'], [['run'], 'Run'], [['camera'], 'Change view']],
	other: [[['move_y', 'move_x'], 'Move'], [['reset'], 'Reset']],
};

/** What shoots, in a game the mouse aims in: its button, or a key if the game took that away. */
function fireKeys(input) {
	const codes = input.keysOf('fire').flatMap(({ keys }) => keys);
	const code = codes.find((name) => name.startsWith('Mouse')) || codes[0];
	return code ? [keyLabel(code)] : [];
}

/** What a player can press, for the hint at the start and the pause screen: [{ keys: ['W', 'S'], does: 'Drive' }]. */
export function controlsOf(game) {
	const { input, player } = game;
	if (!input) return [];
	const own = game.manifest.hud && game.manifest.hud.controls;
	if (Array.isArray(own)) return own.map((item) => ({ keys: [item.keys].flat().map(String), does: String(item.does || '') }));
	// With nothing to drive or walk as, there is only what the mouse does.
	const kind = player && (player.has('vehicle') ? 'vehicle' : player.has('character') ? 'character' : 'other');
	const controls = (kind ? CONTROLS[kind] : [])
		.filter(([from]) => !(input.aiming && from === 'Mouse'))
		.map(([from, does]) => ({ keys: typeof from === 'string' ? [from] : keysFor(input, from), does }));
	// First, as the hint at the start has room for three.
	if (input.aiming) controls.unshift({ keys: ['Mouse'], does: 'Aim' }, { keys: fireKeys(input), does: 'Shoot' });
	return controls.filter(({ keys }) => keys.length);
}

const isSet = (value) => value !== undefined && value !== null;

/**
 * Which widgets the HUD shows. What `manifest.hud` names is taken as it is
 * (`false` hides); what it leaves out follows from the game.
 * `facts`: { vehicle, health, mode, lives, timeLimit, target, laps, goal }.
 */
export function hudPlan(hud, facts) {
	const pick = (name, auto) => (isSet(hud[name]) ? hud[name] : auto);
	const race = facts.mode === 'race' || facts.mode === 'time_trial';
	const speed = pick('speed', facts.vehicle ? 'kmh' : false);
	const timer = pick('timer', race || facts.timeLimit > 0 || facts.mode === 'survive');
	const score = pick('score', facts.mode === 'collect' && !facts.target ? false : 'auto');
	const custom = score && typeof score === 'object' ? score : {};
	return {
		speed: speed ? (SPEEDS[speed] ? speed : 'kmh') : null,
		timer: timer ? (timer === 'up' || timer === 'down' ? timer : facts.timeLimit > 0 ? 'down' : 'up') : null,
		lap: !!pick('lap', race && facts.laps !== 1),
		left: !!pick('left', facts.mode === 'collect' && !facts.target),
		score: score ? {
			label: String(custom.label || (typeof score === 'string' && score !== 'auto' ? score : 'Score')),
			var: String(custom.var || facts.scoreVar || 'score'),
			target: Number(custom.target ?? facts.target) || 0,
			// Unasked for, it appears with the first point.
			auto: score === 'auto' && !facts.target,
		} : null,
		health: !!pick('health', facts.health),
		lives: !!pick('lives', facts.lives > 0),
		waypoint: !!pick('waypoint', race || facts.mode === 'reach_goal'),
		hint: pick('hint', true),
		vars: Object.entries(hud.vars || {}).map(([name, label]) => ({ name, label: typeof label === 'string' ? label : labelOf(name) })),
	};
}

/** What the last screen lists: [{ label, value }]. */
export function resultsOf(game) {
	const { rules, vars } = game;
	const rows = [];
	if (!rules) return rows;
	const { course } = rules;
	// Where the score is the result, a time that ran out says nothing.
	const ranOut = rules.isScored && rules.timeLeft === 0;
	if (!ranOut && (rules.isRace || rules.props.time_limit > 0 || rules.mode === 'reach_goal')) rows.push({ label: 'Time', value: formatTime(rules.clock) });
	if (course && course.lapTimes.length > 1) rows.push({ label: 'Best lap', value: formatTime(course.best) });
	if (rules.record !== null && rules.mode === 'time_trial') rows.push({ label: 'Your record', value: formatTime(rules.record) });
	const score = vars.get(rules.props.var);
	if (score || rules.isScored || rules.best) rows.push({ label: 'Score', value: formatValue(score) });
	if (rules.best) rows.push({ label: rules.isBest ? 'New best' : 'Best', value: formatValue(rules.best) });
	return rows;
}
