<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: MIT -->

# Mixar game runtime

The browser engine behind the games Mixar makes: three.js `WebGPURenderer`
(WebGL 2 fallback) and Rapier physics, driven by one `game.json`. It is built
here, at development time, into the flat files under
`src/scripts/mixar/modules/game_engine/runtime/`, which ship inside the app and
are copied into every game. Mixar itself never runs Node.

This directory is under the MIT License, because its output becomes part of
people's games.

## Commands

```bash
npm ci                         # once: three, Rapier and esbuild, pinned
npm test                       # node --test, no browser needed
npm run build                  # writes the runtime directory; commit the result
node dev_server.mjs drive      # play samples/drive with the play host's headers
node dev_server.mjs /some/folder --port 8123
```

Run `npm run build` after every change under `src/`, `template/` or
`third_party/`. `tests/game_engine/test_runtime_bundle.py` fails while the
committed bundle does not match its sources.

## Layout

| Path | What |
|------|------|
| `src/core/` | The kernel (`game`, `entity`, `component`, `system`, `registry`, `events`, `vars`, `nodes`), and the shell around it: `boot`, `loader`, `manifest`, `script` |
| `src/render/` | Renderer, sun and shadow, sky, bloom, quality presets |
| `src/<package>/` | `input`, `physics`, `vehicle`, `character`, `rules`, `gameplay`, `audio`, `camera`, `ui`, `dev` |
| `src/index.js` | What `import ... from 'mixar'` gives a game's script |
| `template/` | The page. Its `{{PLACEHOLDERS}}` are filled when a game is built |
| `third_party/` | Licences of code ported into `src/`; they go into `THIRD-PARTY-NOTICES.txt` |
| `samples/` | Games to develop against |

## How a page starts

1. `index.html` maps the module names and calls `boot()`.
2. `boot` reads `game.json`, fills its defaults, then fetches the scene, starts
   the GPU and imports the game's scripts at the same time.
3. It makes a `Game`, runs the global scripts, then `game.init()`, which ends in
   the `ready` state. With `screens.title` the ui package shows the title and
   starts the game; without it the shell does.
4. `game.restart()` makes a new `Game` in the same page, on the same renderer and
   the scene already downloaded. The scripts are imported again each time, as
   `script_<name>.js?run=N`, so what they keep in variables at the top of the
   file starts over (`src/core/script_files.js`).

While it runs, `game.spawn('Saw')` copies an entity with everything under it: the
copy of `Teeth` is `Saw#1/Teeth`, `<copy id>/<child id>`. A copy that copies its
own source as it is set up is refused, and so is anything past 3000 entities
(`src/core/spawn_guard.js`).

`window.__mixar` holds `{ game, boot, version }` for debugging.

## Adding a package

Export `install(registry)` from `src/<package>/index.js`, register components,
systems and actions in it, and add it to the list in `src/index.js`. Import three
only as `three/webgpu`, `three/tsl` or `three/addons/...`: the build refuses
anything else. Code that touches the page must be guarded, or its system must set
`static headless = false`, so that `npm test` can step a game without a browser.
