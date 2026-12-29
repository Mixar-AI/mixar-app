// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import { ACTIONS } from './actions.js';
import { Health } from './health.js';
import { Animation, Mover, Spinner } from './motion.js';
import { Spawn } from './spawn.js';
import { GameplaySystem } from './system.js';
import { Checkpoint, Collectible, Goal, Hazard, Trigger } from './zones.js';

/** Registers this package's systems, components and actions. */
export function install(registry) {
	registry.registerSystem(GameplaySystem);
	for (const cls of [Trigger, Collectible, Checkpoint, Goal, Hazard, Spawn, Mover, Spinner, Animation, Health]) registry.registerComponent(cls);
	for (const [name, action] of Object.entries(ACTIONS)) registry.registerAction(name, action);
}
