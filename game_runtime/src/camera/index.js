// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { CameraSystem } from './camera.js';

export { CameraSystem };

/** Registers this package's systems, components and actions. */
export function install(registry) {
	registry.registerSystem(CameraSystem);
}
