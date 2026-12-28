<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Notices

Mixar App is a project of Adeveda Enterprises Private Limited, built on top of Blender.

## Corporate Structure

The Mixar product is developed and operated by:

- **Adeveda Enterprises Private Limited** — a company incorporated in India. Current copyright holder of the Mixar source code and brand assets.
- **Mixar Inc** — a company incorporated in the United States. Operates Mixar's hosted backend services and US-facing commercial operations.

Copyright in this repository is currently held by Adeveda Enterprises Private Limited. An intra-group assignment of intellectual property to Mixar Inc is planned; copyright notices in this repository will be updated to reflect Mixar Inc at that time. The assignment will not affect the GPL-3.0-or-later license under which this source is published, nor users' rights under that license.

Blender is free software. Blender-derived files and upstream materials retain their own notices and licenses. File-level SPDX metadata and [REUSE.toml](REUSE.toml) are the authoritative source for per-file licensing in this repository.

The Mixar name, Mixar logo, Mixie name, and related brand assets are trademarks or pending trademarks of Adeveda Enterprises Private Limited. The source code license does not grant trademark rights, and Mixar brand-asset files (logos, icons, wordmarks) are governed separately by [LICENSES/LicenseRef-Mixar-Brand.txt](LICENSES/LicenseRef-Mixar-Brand.txt) — not by GPL-3.0-or-later. See [TRADEMARKS.md](TRADEMARKS.md).

Mixar hosted backend services are not included in this public source repository.

## Third-Party Software Acknowledgements

### ucupaint

Mixar's texture painting module builds on the open-source [ucupaint](https://github.com/ucupumar/ucupaint) addon by [ucupumar](https://github.com/ucupumar), used under the terms of the GNU General Public License version 3 or later.

Specifically:

- **Asset library** — `src/scripts/mixar/modules/paint/core/lib/lib.blend` is a modified version of ucupaint's `lib_281.blend`, containing layer/channel node groups derived from the original.
- **Layer and channel architecture** — files under `src/scripts/mixar/modules/paint/core/io/connections/`, `src/scripts/mixar/modules/paint/core/layer/create_channels.py`, and parts of the UI under `src/scripts/mixar/modules/paint/ui/` adapt ucupaint's patterns for channel handling, normal/height layer composition, and connection topology. Mixar's adaptations have been substantially modified and integrated with Mixar's wider feature set, but the design lineage is ucupaint's.

ucupaint's license is GPL-3.0-or-later (see [LICENSES/GPL-3.0-or-later.txt](LICENSES/GPL-3.0-or-later.txt)). Mixar's adaptations of ucupaint code are also distributed under GPL-3.0-or-later, consistent with the original license. Per-file SPDX metadata and [REUSE.toml](REUSE.toml) record per-file copyright attribution.

We thank ucupumar for the open-source work that made Mixar's texture-painting module possible.

### Game-engine logos

The Connect engine dialog shows each engine's logo only to name the engine Mixar connects to; this implies no affiliation with or endorsement by either project.

- **Godot** — `src/scripts/mixar/modules/space_mixie_chat/assets/engines/godot.png` is the Godot Engine logo by Andrea Calabró, licensed under [CC BY 4.0](LICENSES/CC-BY-4.0.txt).
- **Unreal Engine** — `src/scripts/mixar/modules/space_mixie_chat/assets/engines/unreal.png`: Unreal, Unreal Engine and the Unreal Engine logo are trademarks or registered trademarks of Epic Games, Inc. ([LICENSES/LicenseRef-Epic-Unreal-Logo.txt](LICENSES/LicenseRef-Epic-Unreal-Logo.txt)).

### Clash Grotesk

The Cinema Mode button uses Clash Grotesk Regular by Indian Type Foundry,
obtained from [Fontshare](https://www.fontshare.com/fonts/clash-grotesk) under
the [ITF Free Font License](LICENSES/LicenseRef-ITF-FFL.txt). The font is used
for application UI only and is excluded from public source snapshots.

### Browser game engine

Mixar's built-in game engine (`game_runtime/`, built into `src/scripts/mixar/modules/game_engine/runtime/`) is copied into every game made with it, so it is distributed under the [MIT License](LICENSES/MIT.txt) rather than the GPL. It includes the work of others, and each game carries their notices in `THIRD-PARTY-NOTICES.txt`:

- **[three.js](https://github.com/mrdoob/three.js)** — `three.core.js`, `three.webgpu.js`, `three.tsl.js` and the addons inside `engine.js`. Copyright 2010-2026 three.js authors, MIT License.
- **[Rapier](https://github.com/dimforge/rapier.js)** — `rapier.js`, the physics engine by Dimforge, minified and otherwise unchanged. [Apache License 2.0](LICENSES/Apache-2.0.txt).
- **[Draco](https://github.com/google/draco)** — `draco_wasm_wrapper.js` and `draco_decoder.wasm`, the mesh decoder by the Draco Authors, unchanged, as distributed with three.js. [Apache License 2.0](LICENSES/Apache-2.0.txt).
- **["Realistic car"](https://git.patch.gg/patch/car.git)** — the vehicle model started from Patch's block at commit `96d732c`. Copyright (c) 2026 Patch, MIT License. That block in turn ported parts of:
  - [Godot Advanced Vehicle](https://github.com/Dechode/Godot-Advanced-Vehicle) (the tyre model) — Copyright (c) 2021 Dechode, MIT License.
  - [Godot Easy Vehicle Physics](https://github.com/DAShoe1/Godot-Easy-Vehicle-Physics) (gearbox, damping, anti-roll bars, driver aids) — Copyright (c) 2024 David Shoemaker, (c) 2021 Dechode, (c) 2024 Baron Wittman, MIT License.
  - [folio-2025](https://github.com/brunosimon/folio-2025) (turning an upset car over) — Copyright (c) 2025 Bruno Simon, MIT License.

No art, models or sounds from those projects are included.
