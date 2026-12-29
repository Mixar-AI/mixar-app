// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { Vehicle } from './component.js';

/** Registers the `vehicle` component. */
export function install(registry) {
	registry.registerComponent(Vehicle);
}
