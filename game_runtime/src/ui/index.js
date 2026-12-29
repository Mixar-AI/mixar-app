// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { UiSystem } from './ui.js';

export { UiSystem };

/** Registers this package's systems, components and actions. */
export function install(registry) {
	registry.registerSystem(UiSystem);
}
