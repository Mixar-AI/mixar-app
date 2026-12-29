// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The playtest bridge's commands, as functions over a Game. They need no
// browser, so Node tests run them against a headless game. There is no
// command that evaluates code, and there must never be one.

import { ENGINE_VERSION } from '../core/version.js';
import { isAim } from './aim.js';
import { holdOf } from './hold.js';
import { EventLog, movedSince, plain, positions, sample, sampledIds, trimmedSnapshot } from './report.js';

const FRAME = 1 / 60;
const SLICE_MS = 12; // work this long, then let the page breathe
const MAX_RUN_SECONDS = 120;
const MAX_STEPS = 64;
const MAX_SAMPLES = 60;
const MAX_WAIT_SECONDS = 60;
const MAX_COUNTDOWN_SECONDS = 15;
/** A run on a slow machine reports what it managed instead of timing out. */
const MAX_WALL_MS = 90000;
const READY_MS = 60000;
const CAPTURE_MS = 20000;
const MAX_IMAGE_CHARS = 300 * 1024;
/** Width factor and JPEG quality, tried in turn until the frame fits. */
const CAPTURE_TRIES = [[1, 0.8], [1, 0.6], [0.75, 0.6], [0.5, 0.5]];

const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Back to the event loop and straight on: a hidden tab slows timers to one a second, but not messages. */
export function breathe() {
	if (typeof MessageChannel === 'undefined') return sleep(0);
	return new Promise((resolve) => {
		const { port1, port2 } = new MessageChannel();
		port1.onmessage = () => {
			port1.close();
			resolve();
		};
		port2.postMessage(0);
	});
}

function withTimeout(promise, ms, message) {
	let timer;
	const late = new Promise((_resolve, reject) => {
		timer = setTimeout(() => reject(new Error(message)), ms);
	});
	return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

export function backendOf(game) {
	return (game.render && game.render.backend) || null;
}

export function status(game) {
	return { engine: ENGINE_VERSION, backend: backendOf(game), player: game.player ? game.player.id : null, snapshot: trimmedSnapshot(game) };
}

/** Past the title screen. `hold`: the game then stands still until the next `run`, `input` or `wait`. */
export async function start(game, { hold = false } = {}, env = {}) {
	const deadline = now() + READY_MS;
	while (game.state === 'loading') {
		stopIfGone(env);
		if (now() > deadline) throw new Error('The game is still loading after 60 s');
		await sleep(50);
	}
	const holder = holdOf(game);
	if (hold) holder.engage();
	else holder.release();
	if (game.state === 'ready') game.start();
	else if (game.state === 'paused') game.resume();
	holder.baseline = hold ? positions(game) : null;
	return { state: game.state };
}

/** Press and let go, in real time: the inputs stay until they are set to null. */
export function input(game, { set = {} } = {}) {
	const holder = holdOf(game);
	if (holder.held) holder.release();
	holder.setInputs(set);
	return { inputs: [...holder.inputs], state: game.state };
}

/**
 * Play the steps as fast as the machine can. `steps`: [{ set, aim, seconds }],
 * where an input stays as it was set until a later step changes it, and so does
 * what the pointer is kept on: an entity's id, or a place in the view [x, y].
 * `hold`: afterwards the game stands still, inputs and all, for the next
 * `run` or a `screenshot` of this very moment; otherwise every input is let go.
 */
export async function run(game, args = {}, env = {}) {
	const { steps = [], ids = null, hold = false, collision_min: minImpulse = 1 } = args;
	const total = checkSteps(steps);
	const every = Math.max(Number(args.sample_every) || total / 20, 0.1, total / (MAX_SAMPLES - 2));
	const holder = holdOf(game);
	const follow = sampledIds(game, ids);
	const events = new EventLog(game, minImpulse);
	const clock = { sliceStart: now(), wallStart: now() };
	const samples = [];
	const aims = [];
	const begin = game.time.elapsed;
	let countdown = 0;
	let topSpeed = 0;
	let stopped = 'completed';
	holder.engage();
	if (!holder.baseline) holder.baseline = positions(game);
	const before = holder.baseline;
	let kept = false;
	try {
		if (steps.length > 0 && game.state === 'paused') game.resume();
		if (steps.length > 0) countdown = await sitOutCountdown(game, holder, clock, env);
		samples.push(sample(game, follow));
		const from = game.time.elapsed;
		let due = every;
		let end = 0;
		for (const step of steps) {
			holder.setInputs(step.set);
			if (step.aim !== undefined) {
				const seen = holder.aimAt(step.aim);
				if (seen) aims.push(plain({ t: game.time.elapsed, ...seen }));
			}
			end += step.seconds;
			// Slow motion makes a second longer than 60 frames, a stopped clock endless.
			let frames = Math.ceil(step.seconds / FRAME) * 5 + 10;
			while (game.time.elapsed - from < end - 1e-6 && game.state === 'playing' && frames-- > 0) {
				holder.advance(FRAME);
				topSpeed = Math.max(topSpeed, playerSpeed(game));
				if (game.time.elapsed - from >= due) {
					samples.push(sample(game, follow));
					due += every;
				}
				if (await overBudget(clock, env)) {
					stopped = 'too_slow';
					break;
				}
			}
			if (game.state !== 'playing') stopped = game.state;
			if (stopped !== 'completed') break;
		}
		const last = samples[samples.length - 1];
		if (game.time.elapsed > last.t + 0.001 || game.state !== last.state) samples.push(sample(game, follow));
		const moved = movedSince(game, before);
		kept = hold;
		return {
			stopped,
			seconds: Math.round((game.time.elapsed - begin) * 1000) / 1000,
			countdown,
			wall_ms: Math.round(now() - clock.wallStart),
			player: game.player ? game.player.id : null,
			top_speed_kmh: Math.round(topSpeed * 36) / 10,
			samples,
			aims,
			moved,
			final: trimmedSnapshot(game, moved),
			events: events.finish(),
			events_dropped: events.dropped,
		};
	} finally {
		events.finish();
		if (!kept) holder.release();
	}
}

/** Real seconds with the page's own loop, for what depends on real time. */
export async function wait(game, { seconds = 1 } = {}) {
	holdOf(game).release();
	await sleep(Math.min(Math.max(Number(seconds) || 0, 0), MAX_WAIT_SECONDS) * 1000);
	return status(game);
}

/** A JPEG of the game as it stands: { mime, base64, width, height, at }. */
export async function screenshot(game, { width = 640 } = {}) {
	const { render } = game;
	if (!render || typeof render.captureFrame !== 'function') throw new Error('This page has no renderer that can take a picture');
	const wide = Math.round(Math.min(Math.max(Number(width) || 640, 64), 1280));
	for (const [scale, quality] of CAPTURE_TRIES) {
		const shot = (async () => {
			if (typeof render.renderOnce === 'function') await render.renderOnce();
			return render.captureFrame({ width: Math.round(wide * scale), type: 'image/jpeg', quality });
		})();
		const frame = await withTimeout(shot, CAPTURE_MS, 'The renderer took longer than 20 s to draw a picture');
		const [head, base64 = ''] = String((frame && frame.dataUrl) || '').split(',');
		const mime = /^data:(image\/[a-z]+);base64$/.exec(head);
		if (!mime || !base64) throw new Error('The renderer returned no picture');
		if (base64.length <= MAX_IMAGE_CHARS) {
			return { mime: mime[1], base64, width: frame.width, height: frame.height, at: Math.round(game.time.elapsed * 1000) / 1000 };
		}
	}
	throw new Error('The picture is too large to send');
}

export const COMMANDS = { status, start, input, run, wait, screenshot };

// --- Internals
function checkSteps(steps) {
	if (!Array.isArray(steps) || steps.length > MAX_STEPS) throw new Error(`run: "steps" must be a list of at most ${MAX_STEPS}`);
	let total = 0;
	for (const step of steps) {
		if (!step || !(step.seconds > 0) || !Number.isFinite(step.seconds)) throw new Error('run: every step needs "seconds" above 0');
		if (!isAim(step.aim)) throw new Error('run: "aim" is an entity\'s name, a place in the view [x, y], or null');
		total += step.seconds;
	}
	if (total > MAX_RUN_SECONDS) throw new Error(`run: at most ${MAX_RUN_SECONDS} s of game time at once`);
	return total;
}

/** Metres a second, of whatever the player drives or walks as; 0 when it says nothing. */
function playerSpeed({ player }) {
	const mover = player && (player.get('vehicle') || player.get('character'));
	return Math.abs(Number(mover && mover.speed)) || 0;
}

function stopIfGone(env) {
	if (env.gone && env.gone()) throw new Error('The game restarted in the middle of the command');
}

/** Yields when the slice is used up. True once the whole run has taken too long. */
async function overBudget(clock, env) {
	if (now() - clock.sliceStart < SLICE_MS) return false;
	await breathe();
	stopIfGone(env);
	clock.sliceStart = now();
	return clock.sliceStart - clock.wallStart > (env.maxWallMs || MAX_WALL_MS);
}

/** A race holds the controls through its 3-2-1: steps pressed then would do nothing. Returns the seconds it took. */
async function sitOutCountdown(game, holder, clock, env) {
	const from = game.time.elapsed;
	let frames = MAX_COUNTDOWN_SECONDS / FRAME;
	while (game.input && game.input.held && game.state === 'playing' && frames-- > 0) {
		holder.advance(FRAME);
		if (await overBudget(clock, env)) break;
	}
	return Math.round((game.time.elapsed - from) * 1000) / 1000;
}
