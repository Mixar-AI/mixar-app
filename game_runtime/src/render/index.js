// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { RenderSystem } from './render_system.js';

export { createGpu } from './gpu.js';
export { RenderSystem };

/** Registers the renderer: `game.render`. */
export function install(registry) {
	registry.registerSystem(RenderSystem);
}
