// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { AudioSystem } from './audio.js';
import { Sound } from './sound.js';

export { AudioSystem };

/** Registers this package's systems, components and actions. */
export function install(registry) {
	registry.registerSystem(AudioSystem);
	registry.registerComponent(Sound);
}
