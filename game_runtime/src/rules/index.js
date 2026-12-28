// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { RulesSystem } from './rules.js';

export { RulesSystem };

/** Registers this package's systems, components and actions. */
export function install(registry) {
	registry.registerSystem(RulesSystem);
}
