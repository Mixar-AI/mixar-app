// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { Body } from './body.js';
import { PhysicsSystem } from './system.js';

/** Registers the physics system and the `body` component. */
export function install(registry) {
	registry.registerSystem(PhysicsSystem);
	registry.registerComponent(Body);
}
