// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { ENGINE_VERSION } from '../core/version.js';
import { backendOf, COMMANDS } from './commands.js';
import { holdOf } from './hold.js';

/** Sessions the app opened in a browser of its own: that page may close itself when the app is gone. */
const OWN_BROWSER = 'headless-';
const MAX_ERRORS = 20;
const MAX_REPLY_CHARS = 3 * 1024 * 1024;
const MAX_FAILURES = 15; // about 25 s without a server
/** A held game goes back to the player if no command follows. */
const HOLD_MS = 30000;

/**
 * The session this page plays for, or null when it is an ordinary page: only a
 * loopback address with `?mxbridge=<session>` has one, never a published game.
 */
export function bridgeSession(location) {
	if (!location || (location.hostname !== '127.0.0.1' && location.hostname !== 'localhost')) return null;
	const session = new URLSearchParams(location.search || '').get('mxbridge') || '';
	return /^[A-Za-z0-9_-]{1,64}$/.test(session) ? session : null;
}

/** What went wrong on the page outside the game's own hooks: scripts that do not load, promises nobody caught. */
export class PageErrors {
	constructor(page = globalThis) {
		this.items = [];
		this._base = page.location ? new URL('./', page.location.href).href : '';
		page.addEventListener('error', (event) => {
			const source = event.target && event.target !== page && (event.target.src || event.target.href);
			if (source) this.add(`Could not load ${source}`, 'page');
			else this.add(event.error || event.message, event.filename ? `${event.filename}:${event.lineno}` : 'page');
		}, true);
		page.addEventListener('unhandledrejection', (event) => this.add(event.reason, 'promise'));
		const { console } = page;
		const log = console.error;
		console.error = (...parts) => {
			this.add(parts.map((part) => (part && part.message) || String(part)).join(' '), 'console');
			log.apply(console, parts);
		};
	}

	add(error, where) {
		const message = this._short((error && error.message) || String(error));
		if (this.items.length >= MAX_ERRORS || this.items.some((item) => item.message === message)) return;
		const stack = error && error.stack ? this._short(error.stack).split('\n').slice(0, 4).join('\n') : undefined;
		this.items.push({ message, where: this._short(where), stack });
	}

	/** The game's own errors first, then the page's; one that says the same as a game error is left out. */
	merged(game) {
		const own = game ? game.errors.map(({ message, where, stack, at }) => ({ message: this._short(message), where, stack: this._short(stack || ''), at })) : [];
		const rest = this.items.filter((item) => !own.some((error) => error.message && item.message.includes(error.message)));
		return [...own, ...rest].slice(0, MAX_ERRORS);
	}

	_short(text) {
		const plain = String(text);
		return this._base ? plain.replaceAll(this._base, '') : plain;
	}
}

/**
 * The page's end of the playtest bridge: says hello, polls for a command, runs
 * it on the current game, replies, and again. One per page, started before any
 * game exists, so that a game that never starts can still say why, and one
 * that restarts keeps its session.
 */
export class BridgeClient {
	/** `env`: { session, page, fetch, errors, location, close }, so a test can stand in for the browser. */
	constructor(env) {
		this.env = env;
		this.session = env.session;
		this.page = env.page || `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
		this.game = null;
		this.stopped = false;
		this._last = null;
		this._greeted = false;
		this._holdTimer = null;
		this._stopState = null;
	}

	attach(game) {
		if (this.game) this.detach(this.game);
		this.game = game;
		this._stopState = game.on('state', ({ state }) => {
			if (state === 'ready') this._say();
		});
	}

	detach(game) {
		if (this.game !== game) return;
		if (this._stopState) this._stopState();
		holdOf(game).release();
		this.game = null;
	}

	describe() {
		return {
			session: this.session,
			page: this.page,
			engine: ENGINE_VERSION,
			backend: this.game ? backendOf(this.game) : null,
			state: this.game ? this.game.state : 'loading',
			errors: this.env.errors ? this.env.errors.merged(this.game) : [],
		};
	}

	/** Poll until the server goes away. */
	async loop() {
		let failures = 0;
		while (!this.stopped) {
			try {
				if (!this._greeted) {
					await this._post('hello', this.describe());
					this._greeted = true;
				}
				const response = await this.env.fetch(`./__bridge/poll?session=${this.session}&page=${this.page}`, { cache: 'no-store' });
				failures = 0;
				if (response.status === 409) this._greeted = false;
				else if (response.status === 200) await this._answer(await response.json());
				else if (response.status !== 204) break; // another page has the session, or the preview has stopped
			} catch {
				failures += 1;
				if (failures >= MAX_FAILURES) break;
				await new Promise((resolve) => setTimeout(resolve, Math.min(200 * 2 ** failures, 2000)));
			}
		}
		this.stop();
	}

	stop() {
		if (this.stopped) return;
		this.stopped = true;
		clearTimeout(this._holdTimer);
		if (this.game) holdOf(this.game).release();
		if (this.session.startsWith(OWN_BROWSER) && this.env.close) this.env.close();
	}

	async execute({ id, cmd, args }) {
		clearTimeout(this._holdTimer);
		const reply = { session: this.session, id };
		const { game } = this;
		try {
			if (cmd === 'reload') Object.assign(reply, { ok: true, result: {} });
			else if (!Object.hasOwn(COMMANDS, cmd)) throw new Error(`The page has no command "${cmd}"`);
			else if (!game) throw new Error('The game has not loaded yet');
			else reply.result = await COMMANDS[cmd](game, args || {}, { gone: () => this.game !== game });
			reply.ok = true;
		} catch (error) {
			reply.ok = false;
			reply.error = (error && error.message) || String(error);
		}
		if (this.game && holdOf(this.game).held) this._holdTimer = setTimeout(() => this.game && holdOf(this.game).release(), HOLD_MS);
		const { backend, state, errors } = this.describe();
		return { ...reply, backend, state, errors };
	}

	// --- Internals
	async _answer(command) {
		// The server hands a command over again when the reply to it got lost.
		if (!this._last || this._last.id !== command.id) this._last = await this.execute(command);
		await this._post('reply', this._last);
		if (command.cmd === 'reload' && this._last.ok) {
			this.stopped = true;
			this.env.location.reload();
		}
	}

	async _post(what, payload) {
		let body = JSON.stringify(payload);
		if (body.length > MAX_REPLY_CHARS) body = JSON.stringify({ ...payload, ok: false, result: null, error: 'The answer is too large to send' });
		const response = await this.env.fetch(`./__bridge/${what}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body });
		if (!response.ok) throw new Error(`${what}: ${response.status}`);
	}

	/** Tell the server the game has moved on (loading -> ready) while a poll is held. */
	_say() {
		this._post('hello', this.describe()).catch(() => {});
	}
}

let client = null;

/** This page's client: started on the first call, null for good on an ordinary page. */
export function pageClient() {
	if (client || typeof window === 'undefined' || typeof document === 'undefined') return client;
	const session = bridgeSession(window.location);
	if (!session) return null;
	client = new BridgeClient({
		session,
		fetch: (...args) => window.fetch(...args),
		errors: new PageErrors(window),
		location: window.location,
		close: () => window.close(),
	});
	client.loop();
	return client;
}
