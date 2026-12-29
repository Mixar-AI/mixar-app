// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { bool, choice, color, isObject, list, number, vector } from './manifest_values.js';

const SHAPES = ['box', 'sphere', 'cylinder', 'capsule', 'cone', 'plane'];

/** The manifest's `entities`: usable entries only, each parent before its children. */
export function normalizeEntities(value, issues) {
	const seen = new Set();
	const entities = [];
	list(value, 'entities', issues).forEach((raw, index) => {
		const def = normalizeEntity(raw, `entities[${index}]`, issues);
		if (!def) return;
		if (seen.has(def.id)) {
			issues.error(`entities[${index}]: two entities are called "${def.id}"; the second is left out`);
			return;
		}
		seen.add(def.id);
		entities.push(def);
	});
	return parentsFirst(entities, issues);
}

function normalizeEntity(raw, where, issues) {
	if (!isObject(raw)) {
		issues.error(`${where} is not an object`);
		return null;
	}
	if (typeof raw.id !== 'string' || !raw.id) {
		issues.error(`${where} needs an "id"`);
		return null;
	}
	const at = `entity "${raw.id}"`;
	const def = { ...raw, tags: tags(raw.tags, at, issues), components: components(raw.components, at, issues) };
	def.active = bool(raw.active, true, `${at}: active`, issues);

	if (raw.node !== undefined && raw.node !== null) {
		if (typeof raw.node !== 'string' || !raw.node) {
			issues.error(`${at}: node must be the name of a scene object`);
			return null;
		}
		for (const key of ['primitive', 'transform', 'parent']) {
			if (raw[key] === undefined || raw[key] === null) continue;
			issues.warn(`${at}: "${key}" is ignored on an entity with a "node"`);
			delete def[key];
		}
		return def;
	}
	delete def.node;
	def.primitive = primitive(raw.primitive, at, issues);
	if (!def.primitive) delete def.primitive;
	def.transform = transform(raw.transform, at, issues);
	if (raw.parent === undefined || raw.parent === null || raw.parent === '') delete def.parent;
	else if (typeof raw.parent !== 'string') {
		issues.error(`${at}: parent must be an entity id`);
		delete def.parent;
	}
	return def;
}

function tags(value, at, issues) {
	const all = list(value, `${at}: tags`, issues);
	return [...new Set(all.filter((tag) => typeof tag === 'string' && tag))];
}

/** Each component's own defaults are its class's; here only the shape is checked. `true` is short for `{}`. */
function components(value, at, issues) {
	if (value === undefined || value === null) return {};
	if (!isObject(value)) {
		issues.error(`${at}: components must be an object`);
		return {};
	}
	const out = {};
	for (const [type, props] of Object.entries(value)) {
		if (props === null || props === false) continue;
		if (isObject(props)) out[type] = { ...props };
		else if (props === true) out[type] = {};
		else issues.error(`${at}: component "${type}" must be an object`);
	}
	return out;
}

function primitive(value, at, issues) {
	if (value === undefined || value === null) return null;
	if (!isObject(value)) {
		issues.error(`${at}: primitive must be an object`);
		return null;
	}
	const where = `${at}: primitive`;
	return {
		...value,
		shape: choice(value.shape, SHAPES, 'box', `${where}.shape`, issues),
		size: vector(value.size, 3, [1, 1, 1], `${where}.size`, issues),
		radius: number(value.radius, 0.5, `${where}.radius`, issues, 0.001),
		height: number(value.height, 1, `${where}.height`, issues, 0.001),
		color: color(value.color, '#9aa0a6', `${where}.color`, issues),
		visible: bool(value.visible, true, `${where}.visible`, issues),
	};
}

function transform(value, at, issues) {
	const source = isObject(value) ? value : {};
	if (value !== undefined && value !== null && !isObject(value)) issues.warn(`${at}: transform must be an object`);
	const where = `${at}: transform`;
	let rotation = vector(source.rotation, 4, [0, 0, 0, 1], `${where}.rotation`, issues);
	if (Math.hypot(...rotation) < 1e-6) {
		issues.warn(`${where}.rotation is all zeros`);
		rotation = [0, 0, 0, 1];
	}
	const scale = typeof source.scale === 'number' && Number.isFinite(source.scale)
		? [source.scale, source.scale, source.scale]
		: vector(source.scale, 3, [1, 1, 1], `${where}.scale`, issues);
	return { position: vector(source.position, 3, [0, 0, 0], `${where}.position`, issues), rotation, scale };
}

/** The kernel makes entities in order and needs a parent to exist first. A missing or circular parent is dropped. */
function parentsFirst(entities, issues) {
	const byId = new Map(entities.map((def) => [def.id, def]));
	const done = new Set();
	const visiting = new Set();
	const ordered = [];
	const place = (def) => {
		if (done.has(def.id)) return;
		visiting.add(def.id);
		if (def.parent) {
			const parent = byId.get(def.parent);
			if (!parent) {
				issues.error(`entity "${def.id}": no entity is called "${def.parent}" (its parent)`);
				delete def.parent;
			} else if (visiting.has(parent.id)) {
				issues.error(`entity "${def.id}": its parent "${def.parent}" is also its child`);
				delete def.parent;
			} else {
				place(parent);
			}
		}
		visiting.delete(def.id);
		done.add(def.id);
		ordered.push(def);
	};
	entities.forEach(place);
	return ordered;
}
