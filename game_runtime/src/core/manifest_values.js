// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// How the manifest normaliser reads one value: the value if it is usable, else the default plus a warning.

const MAX_ISSUES = 200;
const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;

export class Issues {
	constructor() {
		this.errors = [];
		this.warnings = [];
	}
	error(message) {
		if (this.errors.length < MAX_ISSUES) this.errors.push(message);
	}
	warn(message) {
		if (this.warnings.length < MAX_ISSUES) this.warnings.push(message);
	}
}

export const isObject = (value) => typeof value === 'object' && value !== null && !Array.isArray(value);

const show = (value) => {
	try {
		const shown = JSON.stringify(value);
		return shown === undefined ? String(value) : shown.slice(0, 60);
	} catch {
		return typeof value;
	}
};

export function number(value, fallback, where, issues, min = -Infinity, max = Infinity) {
	if (value === undefined || value === null) return fallback;
	if (typeof value !== 'number' || !Number.isFinite(value)) {
		issues.warn(`${where}: ${show(value)} is not a number, using ${fallback}`);
		return fallback;
	}
	if (value >= min && value <= max) return value;
	const clamped = Math.min(Math.max(value, min), max);
	issues.warn(`${where}: ${value} is out of range, using ${clamped}`);
	return clamped;
}

export function bool(value, fallback, where, issues) {
	if (value === undefined || value === null) return fallback;
	if (typeof value === 'boolean') return value;
	issues.warn(`${where}: ${show(value)} is not true or false, using ${fallback}`);
	return fallback;
}

export function text(value, fallback) {
	return typeof value === 'string' ? value : fallback;
}

export function choice(value, allowed, fallback, where, issues) {
	if (value === undefined || value === null) return fallback;
	if (allowed.includes(value)) return value;
	issues.warn(`${where}: ${show(value)} is not one of ${allowed.join(', ')}, using ${fallback}`);
	return fallback;
}

/** `#rgb` or `#rrggbb`. */
export function color(value, fallback, where, issues) {
	if (value === undefined || value === null) return fallback;
	if (typeof value === 'string' && HEX.test(value)) return value;
	issues.warn(`${where}: ${show(value)} is not a #rrggbb colour, using ${fallback}`);
	return fallback;
}

export function vector(value, size, fallback, where, issues) {
	if (value === undefined || value === null) return fallback;
	if (Array.isArray(value) && value.length === size && value.every((n) => typeof n === 'number' && Number.isFinite(n))) {
		return [...value];
	}
	issues.warn(`${where}: ${show(value)} is not ${size} numbers`);
	return fallback;
}

export function list(value, where, issues) {
	if (value === undefined || value === null) return [];
	if (Array.isArray(value)) return [...value];
	issues.warn(`${where} must be a list`);
	return [];
}
