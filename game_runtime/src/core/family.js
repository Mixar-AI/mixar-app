// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * Entities that sit under other entities. Which ones do is read from the
 * three.js objects, so it is the same for a part of a GLB and for a marker
 * put under a `parent`, however many plain objects lie between the two.
 */

/** The entity this one sits under, or null. */
export function carrierOf(entity) {
	const { game, object3d } = entity;
	return object3d ? game.entityOf(object3d.parent) : null;
}

/** Whether `entity` sits under `above`, however far down. */
export function isUnder(entity, above) {
	let carrier = carrierOf(entity);
	while (carrier && carrier !== above) carrier = carrierOf(carrier);
	return !!carrier;
}

/** Every entity under this one, each after the one it sits under. */
export function entitiesUnder(entity) {
	const { game, object3d } = entity;
	const found = [];
	if (!object3d) return found;
	object3d.traverse((object) => {
		const child = object === object3d ? null : game._byObject.get(object);
		if (child && !child.destroyed) found.push(child);
	});
	return found;
}

/** Whether an entity should be active: its own switch is on, and so is everything it sits under. */
export function shouldBeActive(entity) {
	const carrier = carrierOf(entity);
	return entity._on && (!carrier || carrier.active);
}

/** Draw it if it's switched on. A `primitive` made invisible, as walls that only stop things are, stays that way. */
export function showOwn(entity) {
	const { def, object3d } = entity;
	if (object3d) object3d.visible = entity._on && !(def.primitive && def.primitive.visible === false);
}

/**
 * Bring `active` up to date for an entity and all under it, and tell those it
 * changed for (unless `quietly`). Every entity keeps its own switch, so what
 * was off before the one above it went off is still off when that comes back.
 * All are settled before the first is told: a listener may look at, switch or
 * destroy any of them. Three.js hides what's under a hidden object, so only
 * the entities that come back are shown.
 */
export function settleActive(entity, { quietly = false } = {}) {
	const changed = [];
	for (const one of [entity, ...entitiesUnder(entity)]) {
		const active = shouldBeActive(one);
		if (one.active === active) continue;
		one.active = active;
		if (active) showOwn(one);
		changed.push([one, active]);
	}
	if (quietly) return;
	for (const [one, active] of changed) {
		if (!one.destroyed && one.active === active) one.emit('active_changed', { active });
	}
}

/**
 * Put `copy`, a clone of the source's object, into the scene: beside the source,
 * unless that is under something switched off (a shelf of prefabs). Then it's
 * beside that, or it would be off too. `position` and `rotation` are the source's parent's.
 */
export function placeCopy(source, copy, { position, rotation }) {
	if (position) copy.position.fromArray(position);
	if (rotation) copy.quaternion.fromArray(rotation);
	const { scene } = source.game;
	const beside = source.object3d.parent || scene;
	beside?.add(copy);
	let home = beside;
	for (let carrier = carrierOf(source); carrier && !carrier.active; carrier = carrierOf(carrier)) home = carrier.object3d.parent || scene;
	if (home && home !== beside) home.attach(copy); // Keeps its place in the world
}

/**
 * What to make for a copy of `source` called `id`, and of every entity under
 * it: `[[def, object3d], ...]`, each after the one it sits under. `copy` is a
 * fresh clone of the source's object, whose children are in the same order.
 * `Blade` under it becomes `<id>/Blade`, and stays that in a copy of the copy.
 */
export function copyFamily(source, id, copy) {
	const { entities, _byObject } = source.game;
	const ids = new Map([[source.id, id]]);
	const family = [[copyDef(source, { id }), copy]];
	const taken = new Set([id]);
	const nameFor = (child) => {
		const own = `${id}/${child.id.startsWith(`${source.id}/`) ? child.id.slice(source.id.length + 1) : child.id}`;
		let name = own;
		for (let n = 2; entities.has(name) || taken.has(name); n++) name = `${own}#${n}`;
		taken.add(name);
		return name;
	};
	const walk = (object, twin) => object.children.forEach((child, i) => {
		if (!twin.children[i]) return;
		const entity = _byObject.get(child);
		if (entity && !entity.destroyed) {
			const def = copyDef(entity, { id: nameFor(entity) });
			if (def.parent) def.parent = ids.get(def.parent) || def.parent;
			ids.set(entity.id, def.id);
			family.push([def, twin.children[i]]);
		}
		walk(child, twin.children[i]);
	});
	walk(source.object3d, copy);
	return family;
}

/** `copyOf`: the entity of the manifest it is a copy of in the end, for a copy of a copy too. */
const copyDef = ({ def }, changes) => ({ ...def, ...changes, copyOf: def.copyOf || def.id, components: structuredClone(def.components || {}) });
