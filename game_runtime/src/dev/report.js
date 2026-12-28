// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// What a playtest reads back: small, JSON-safe views of a running game.

import * as THREE from 'three/webgpu';

import { isUnder } from '../core/family.js';

const MAX_ENTITIES = 40;
const MAX_SAMPLED = 8;
const MAX_EVENTS = 80;
const MAX_COLLISIONS = 10;
const MAX_TRIGGERS = 24;
const MAX_VARS = 24;
const MOVED = 0.05; // metres: less than this is settling, not moving
const EVENTS = ['state', 'collected', 'checkpoint', 'lap', 'respawn', 'message', 'error'];
/** What a component's snapshot may add to a sample. */
const SAMPLE_KEYS = ['speed', 'speed_kmh', 'grounded', 'upside_down', 'gear'];

const round = (value) => Math.round(value * 1000) / 1000;
const isEntity = (value) => !!value && typeof value === 'object' && typeof value.id === 'string' && 'object3d' in value;

/** A JSON-safe copy of an event or snapshot value: entities become their ids, and nothing is deep or long. */
export function plain(value, depth = 3) {
	if (value === null || value === undefined) return null;
	if (typeof value === 'number') return Number.isFinite(value) ? round(value) : null;
	if (typeof value === 'string') return value.slice(0, 400);
	if (typeof value === 'boolean') return value;
	if (typeof value !== 'object') return null;
	if (isEntity(value)) return value.id;
	if (value.isVector3) return [round(value.x), round(value.y), round(value.z)];
	if (depth <= 0) return null;
	if (Array.isArray(value)) return value.slice(0, 32).map((item) => plain(item, depth - 1));
	const out = {};
	for (const [key, item] of Object.entries(value).slice(0, 32)) if (typeof item !== 'function') out[key] = plain(item, depth - 1);
	return out;
}

function vars(game) {
	return Object.fromEntries(Object.entries(game.vars.all()).slice(0, MAX_VARS).map(([name, value]) => [name, plain(value, 1)]));
}

/** The entities worth following: the ones asked for and the player, else whatever drives or walks. */
export function sampledIds(game, ids = null) {
	const wanted = new Set((ids || []).filter((id) => game.find(id)));
	if (game.player) wanted.add(game.player.id);
	if (wanted.size === 0) for (const entity of game.entities.values()) if (entity.has('vehicle') || entity.has('character')) wanted.add(entity.id);
	return [...wanted].slice(0, MAX_SAMPLED);
}

/** One moment: { t, state, vars, entities: { id: { position, rotation, speed... } } }. `t` is game time. */
export function sample(game, ids) {
	const entities = {};
	for (const id of ids) {
		const entity = game.find(id);
		if (!entity) continue;
		const snap = plain(entity.snapshot(), 4);
		const view = { position: snap.position, rotation: snap.rotation };
		for (const component of Object.values(snap.components)) {
			if (!component || typeof component !== 'object') continue;
			for (const key of SAMPLE_KEYS) if (component[key] !== undefined && component[key] !== null) view[key] = component[key];
		}
		entities[id] = view;
	}
	return { t: round(game.time.elapsed), state: game.state, vars: vars(game), entities };
}

const spot = new THREE.Vector3();

/** Where everything is now, in the world: { id: [x, y, z] }. */
export function positions(game) {
	const at = {};
	for (const entity of game.entities.values()) at[entity.id] = entity.object3d.getWorldPosition(spot).toArray();
	return at;
}

/** What is not where it was in `before`, furthest first: [{ id, distance }]. */
export function movedSince(game, before) {
	const moved = [];
	for (const entity of game.entities.values()) {
		const from = before && before[entity.id];
		if (!from) continue;
		const { x, y, z } = entity.object3d.getWorldPosition(spot);
		const distance = Math.hypot(x - from[0], y - from[1], z - from[2]);
		if (distance > MOVED || !Number.isFinite(distance)) moved.push({ id: entity.id, distance: Number.isFinite(distance) ? round(distance) : null });
	}
	return moved.sort((a, b) => (b.distance ?? Infinity) - (a.distance ?? Infinity)).slice(0, 20);
}

/**
 * `game.snapshot()`, short enough for an agent to read: the player first, and
 * without the scenery (an entity that is only a body and has not moved).
 */
export function trimmedSnapshot(game, moved = []) {
	const snap = game.snapshot();
	const player = game.player ? game.player.id : null;
	const still = new Set(snap.entities.map((entity) => entity.id));
	for (const { id } of moved) still.delete(id);
	const isScenery = ({ id }) => {
		const entity = game.find(id);
		return id !== player && still.has(id) && !!entity && [...entity.components.keys()].every((type) => type === 'body');
	};
	const kept = snap.entities.filter((entity) => !isScenery(entity)).sort((a, b) => (b.id === player) - (a.id === player));
	const shown = kept.slice(0, MAX_ENTITIES).map((entity) => plain(entity, 5));
	return {
		state: snap.state,
		time: snap.time,
		player,
		vars: vars(game),
		entities: shown,
		entities_omitted: snap.entities.length - shown.length,
		systems: plain(snap.systems, 4),
	};
}

/**
 * Listens to a game while a command runs. Collisions keep only the hardest few: a car on a road makes hundreds. What the
 * player went into and out of has a limit of its own too, so a car rocking on a trigger's edge can't push out how it ended.
 */
export class EventLog {
	constructor(game, minImpulse = 1) {
		this.game = game;
		this.minImpulse = minImpulse;
		this.items = [];
		this.collisions = [];
		this.triggers = [];
		this.dropped = 0;
		this._stops = EVENTS.map((name) => game.on(name, (payload) => this._add(name, payload)));
		this._stops.push(
			game.on('collision', (payload) => this._collision(payload)),
			game.on('trigger_enter', (payload) => this._trigger('trigger_enter', payload)),
			game.on('trigger_exit', (payload) => this._trigger('trigger_exit', payload)),
		);
	}

	_entry(event, payload) {
		const { stack, ...rest } = plain(payload, 2) || {};
		return { t: round(this.game.time.elapsed), event, ...rest };
	}

	_add(name, payload) {
		if (this.items.length < MAX_EVENTS) this.items.push(this._entry(name, payload));
		else this.dropped += 1;
	}

	_collision(payload) {
		const impulse = Math.abs(Number(payload && payload.impulse)) || 0;
		if (impulse < this.minImpulse) return;
		const list = this.collisions;
		if (list.length >= MAX_COLLISIONS) {
			this.dropped += 1;
			if (impulse <= list[list.length - 1].impulse) return;
			list.pop();
		}
		list.push({ ...this._entry('collision', payload), impulse: round(impulse) });
		list.sort((a, b) => b.impulse - a.impulse);
	}

	/** `entity` is the volume, `other` what went in. Only the player's: a level may be full of things that roll through others. */
	_trigger(name, payload) {
		const { entity, other } = payload || {};
		const { player } = this.game;
		if (!player || !isEntity(entity) || (other !== player && entity !== player)) return;
		// `collected` says it for a coin, and what the player carries it is always in.
		if (entity.get('collectible')?.taken || isUnder(entity, player)) return;
		if (this.triggers.length < MAX_TRIGGERS) this.triggers.push(this._entry(name, { entity, other }));
		else this.dropped += 1;
	}

	/** Stop listening; everything seen, in order. Going into something comes before what that set off. */
	finish() {
		for (const stop of this._stops) stop();
		return [...this.triggers, ...this.items, ...this.collisions].sort((a, b) => a.t - b.t);
	}
}
