// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * What a game remembers in this browser (the volume, a best lap), through the
 * shell's `platform.storage` (core/storage.js), which copes with a browser
 * that refuses storage. With no shell, as in a headless game, nothing is kept.
 */
export function recall(game, name, fallback = null) {
	const value = game.platform.storage?.get?.(name, null);
	return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

export function remember(game, name, value) {
	game.platform.storage?.set?.(name, value);
}
