// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// The engine's public surface: what a game script gets from `import ... from 'mixar'`.
import * as THREE from 'three/webgpu';

import { defaultRegistry } from './core/registry.js';
import { installScript } from './core/script.js';
import { install as installAudio } from './audio/index.js';
import { install as installCamera } from './camera/index.js';
import { install as installCharacter } from './character/index.js';
import { install as installDev } from './dev/index.js';
import { install as installGameplay } from './gameplay/index.js';
import { install as installInput } from './input/index.js';
import { install as installPhysics } from './physics/index.js';
import { install as installRender } from './render/index.js';
import { install as installRules } from './rules/index.js';
import { install as installUi } from './ui/index.js';
import { install as installVehicle } from './vehicle/index.js';

export { boot } from './core/boot.js';
export { Behaviour, Component } from './core/component.js';
export { Emitter } from './core/events.js';
export { Entity } from './core/entity.js';
export { Game } from './core/game.js';
export { normalizeManifest } from './core/manifest.js';
export { applyTransform, makePrimitive } from './core/nodes.js';
export { Registry, defaultRegistry } from './core/registry.js';
export { System } from './core/system.js';
export { ENGINE_VERSION, MANIFEST_FORMAT } from './core/version.js';
export { THREE };

for (const install of [
	installInput, installPhysics, installVehicle, installCharacter, installRules, installGameplay,
	installAudio, installCamera, installUi, installRender, installDev, installScript,
]) install(defaultRegistry);

/** Shorthands for a game's own scripts: add to the registry every game on this page starts from. */
export const registerComponent = (cls) => defaultRegistry.registerComponent(cls);
export const registerSystem = (cls) => defaultRegistry.registerSystem(cls);
export const registerAction = (name, fn) => defaultRegistry.registerAction(name, fn);
