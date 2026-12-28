// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { InputSystem } from './input.js';

export { InputSystem };

/** Registers this package's systems, components and actions. */
export function install(registry) {
	registry.registerSystem(InputSystem);
}
