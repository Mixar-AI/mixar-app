// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/** What a body weighs, in kilograms, as well as can be told. */
function massOf(entity) {
	if (!entity) return 0;
	const { body } = entity;
	try {
		const mass = body && typeof body.mass === 'function' ? body.mass() : 0;
		if (mass > 0) return mass;
	} catch {
		// A body on its way out.
	}
	return Number(entity.get('body')?.props.mass) || (entity.has('vehicle') ? 1300 : 0);
}

/**
 * How hard a `collision` was for `entity`, 0 to 1. An impulse divided by the
 * mass is the change of speed: under about 1 m/s nobody notices, 12 m/s and up is a crash.
 */
export function impactOf({ impulse = 0, entity: a, other: b }, entity = a) {
	const mass = massOf(entity) || massOf(entity === a ? b : a) || 80;
	const change = Math.abs(impulse) / mass;
	return Math.min(1, Math.max(0, (change - 0.8) / 11));
}
