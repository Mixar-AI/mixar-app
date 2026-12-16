<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Mixar (Blender client)

**Mixar is a custom fork of Blender 5.0 that turns Blender into an AI-powered 3D content creation tool** — layered texture painting, AI 3D generation, and a real-time chat agent that drives the scene. This repo is the **desktop client**; the AI backend is the separate `mixar-backend` repo (FastAPI), and the admin dashboard is `mixar-admin-dashboard`.

## Overlay Build Model (the #1 thing to understand)

All Mixar source lives in `/src` and is rsync'd **on top of** upstream Blender at build time:

```text
upstream/    Blender 5.0 source (git submodule)
src/         Mixar overlay — ALL Mixar code goes here
source/      GENERATED: upstream/ copied here, then src/ overlaid. NEVER edit directly.
build/<env>/ CMake build output (e.g. build/Prod/bin, build/Dev/bin)
```

- Python → `src/scripts/mixar/modules/{module}`; C/C++ → `src/source/blender/`.
- **Never run `cmake`/`make` inside `source/`** — always `make build` (overlay must run first).
- CMake install clears the bundled `scripts/mixar` package before recopying, so incremental builds can't retain Python modules deleted from `/src`.
- **Git worktrees build out of the box**: `settings.sh` falls back to the main checkout's `upstream/` (multi-GB submodule linked worktrees don't carry; read-only rsync source, warns if it isn't at the pinned commit). Override with `MIXAR_UPSTREAM_DIR`; each worktree still assembles its own `source/` and `build/` — never share those.
- **macOS dev codesign (optional)**: `MIXAR_DEV_SIGN_ID` in `.env` makes `build.sh` re-sign the built `Mixar` executable with a stable self-signed identity (one-time setup: `scripts/unix/setup_dev_codesign.sh`), so the Keychain "Always Allow" sticks across rebuilds instead of every ad-hoc signature reading as a new identity. Signs with `get-task-allow` to keep lldb attach working. Local dev only — release signing stays in `package.sh`.

## Build, Run, Test

```bash
make init            # git submodules + LFS
make build           # overlay + CMake + compile + install packages (scripts/unix/build.sh)
make clean_build     # wipe source/ and rebuild
make install         # install Python packages into embedded Blender Python
make run [Prod|Dev]  # launch the built app (default build/Dev)

python -m pytest -q  # standalone suite, runs OUTSIDE Blender (root conftest.py stubs bpy)
python -m pytest -q src/scripts/mixar/modules/testing  # legacy/embedded suite (needs runtime deps)
```

- `pytest.ini` testpaths: `tests/`, plus in-tree suites under `space_mixie_chat/tests` and `paint/{layered_build,procedural_materials}/tests`. `pythonpath = src/scripts`.
- Because `bpy` is a MagicMock in tests, `bpy.types.Operator` subclasses are mocks — operator logic is pinned via source-level/`ast` tests (see `tests/moodboard/`, `tests/test_job_queue_download.py`).
- The root `conftest.py` imports the REAL `numpy`/`PIL` before collection. `modules/testing/mock_bpy` stubs "third-party modules that may not be available" only when they are ABSENT from `sys.modules`, so without that preload whichever test imported it first decided whether PIL was real for the whole session — image tests then silently skipped, or ran against a MagicMock handing back empty bytes.
- Config: env vars in `.env` (copy `.env.example`; never commit `.env`) → `scripts/unix/settings.sh` → `scripts/generate_config.py` emits runtime `mixar.json`. C++ env header generated at `source/creator/mixar_env_config.h`. `MIXAR_ENV=Prod` targets `https://api.mixar.app`; `Dev` targets a dev backend (and is the only env where dev-bypass credentials are allowed — the build aborts otherwise).

### GUI E2E: the QA harness (MISSION-CRITICAL — this is how features ship)
The QA harness drives the REAL built app like a human — semantic clicks by
operator-id/prop/surface (no pixel guessing), drags, file drops, targeted
screenshots you must actually READ — and runs replayable E2E scenarios (agent
chat, Agent Bubble custom targets, moodboard graph, Director timeline, full
image→3D→retopology pipeline). **A feature is DONE only when the running app
has proven it: state asserts AND vision, plus a scenario left behind.** Before
any feature work, read the playbook:
- Harness: private repo `github.com/Mixar-AI/mixar-qa-harness` — clone it
  anywhere and export that path as `$QA_HARNESS`. Read `README.md`
  (architecture + hard-won gotchas), `SHIP_LOOP.md` (the
  build→drive→verify→encode→ship contract), `UX_CHECKLIST.md` (checkable
  "looks right" criteria).
- In-app C++ half (introspection RNA, custom-surface targets, drop hook):
  in THIS repo's `develop`, so every branch cut from it is drivable — build Dev.
- Run: `cd "$QA_HARNESS" && ./run_qa_app.sh` then
  `python3 driver/qa_client.py status`; full suite `./run_scenarios.sh`
  (spends real credits; one isolated app reloads clean startup state between
  scenarios); MCP tools available as the `mixar-qa` server.
- New custom-drawn UI is unshippable until it exports QA targets
  (`Mixar_qa_register_target_provider` — read the surface's OWN hit-test
  geometry, never duplicate it).

## Code Rules

- No file larger than **500 lines** — split aggressively. Use C++ for performance-critical paths.
- Module layout (strict): `constants.py` at module root; `core/` for logic; `ui/` for auto-discovered UI split into `properties/`, `operators/`, `panels/`, `menus/`, `lists/`. **Properties and operators stay in separate folders.**
- Cross-module shared code goes in `modules/common/` (`common/utils` for utilities).
- **Always update this CLAUDE.md** when features are added/modified/deleted.

## Bootstrap & Registration

`src/scripts/startup/bootstrap/__init__.py` loads everything in 4 phases:

1. **Package setup** — synthetic packages for `src/scripts/mixar/` (no `__init__.py` needed in most subdirs).
2. **Network** — `modules/common/network.configure_network()`: exports the resolved proxy to the environment and installs the OS trust store (`truststore`) by replacing `ssl.SSLContext`. Must precede every bootstrap module — only contexts created afterwards are affected.
3. **Bootstrap modules** — `src/scripts/mixar/bootstrap/*.py`, each with `register()`/`unregister()` (agent connection, paint module, generation catalog cache, update checker, sandbox supervisor, etc.).
4. **UI auto-discovery** — every file under `modules/**/ui/` is loaded in time-budgeted (~4ms/frame) batches: properties first (priority 0), then operators/core (1), then panels/menus/headers (2).

Rules: expose a `classes` tuple and let the fallback mechanism register it — only hand-write `register()`/`unregister()` when genuinely needed. For cross-directory property dependencies, drive import order via the module's `__init__.py` (reference: `paint/__init__.py`).

## Modules (`src/scripts/mixar/modules/`)

| Module | Purpose |
|--------|---------|
| **paint** (largest) | Layer-based texture painting: node trees, modifiers, baking, procedural materials/MatGen, decals, UDIM, vertex colors, asset export; agent-facing layer-stack tools in `paint/core/agent_tools` |
| **addon_project** | Blender-local production add-on workspace. The versioned `addon_project_v1` RPC supports relative-path inspect/search/read, staged multi-file patches, commit, checks/reload, history, and rollback. The **one-time "add-on projects root"** (`workspace.py`, persisted machine-locally in `workspace.json` next to `registry.json` — never on the wire) **is itself THE linked project**: every add-on is a top-level package inside it (so describe/search/read span ALL add-ons; `MAX_PROJECT_FILES` raised to 2000 for workspace scale, still failing closed with `project_too_large`), and the ACTIVE add-on is just the manifest entrypoint. Choosing the root links it and sets the scene props; "Set Active Add-on" (dynamic-enum select, module-level items cache for enum-string lifetime) and the New Add-on **native folder picker** (pre-rooted inside the root via trailing-separator `directory`; a props dialog would hide behind the always-on-top Agent Bubble window) only move the entrypoint via `set_entrypoint` — an empty new subfolder activates once it has `__init__.py`. Outside-root picks and "Link Existing Folder" still link standalone per-folder projects (unchanged escape hatch) — a standalone root must have a Blender-importable folder name (letters, numbers, underscores, not starting with a number) or already contain a valid inner add-on package; invalid names are rejected before any metadata is written, with a safe rename suggestion (`validate_project_root`). Linked-state controls show the project name, the workspace menu, Open Source, Test & Reload, and the labelled More menu (`ui/menus.py`: entrypoint / undo-last / unlink). `run_checks` takes an optional client-defined `entrypoint` param (validated single top-level module resolving in the project; falls back to the manifest entrypoint) so the agent can target one add-on of the workspace; for stamped workspace projects the STATIC pass is scoped to that add-on's folder (a syntax error in an unrelated add-on can't block it — reported paths stay project-relative), while standalone roots keep the full-tree pass. Client-defined `addon_project.set_enabled` RPC (`enabled` bool; optional `uninstall`, only with `enabled=False`; same optional `entrypoint`) drives structured enable/disable/uninstall via `installer.py` counterparts — like reload-checks it is marshalled to the MAIN thread in `connection_manager.py` (`addon_utils.enable/disable` run register()/unregister() and prefs writes). Enable reuses the idempotent install path; disable is `addon_utils.disable(default_set=True)` (prefs auto-save, link kept) and is OWNERSHIP-checked (our install link, or the enabled module's `__file__` under the project root — otherwise structured `not_installed_by_mixar` refusal, no stamp); uninstall removes ONLY this project's own symlink (foreign dir/file/symlink fails closed untouched — checked BEFORE disabling, since a same-named foreign add-on isn't ours to stop; project source files are never touched). `addon_state.json` (next to `workspace.json`) records BOTH deliberate disables and successful enables: run_checks skips auto-enable for stamped entrypoints (`install.reason = "disabled_by_user"`, checks stay success-true), and a link-present-but-not-enabled entrypoint WITH an enable record is a NATIVE Preferences disable — run_checks honors it and persists the stamp; without a record it re-enables (stale links, enables that never persisted to prefs). Explicit enable clears the stamp and records the enable; disable/uninstall clear the enable record. **The workspace root is never installable, and workspace-ness is a manifest STAMP**: `link_workspace_root` writes `"workspace": true` into the manifest and every `allow_root_package` guard plus the self-heal key on that stamp, never on a live comparison with the saved `workspace.json` (an abandoned old root keeps its guards; a never-stamped standalone folder is never healed). `infer_entrypoint`/`set_entrypoint`/the optional `entrypoint` params reject the root-package shape for stamped projects (`invalid_entrypoint`; standalone projects keep shape (a)), `install_addon(allow_root_package=False)` refuses to symlink the root, `set_workspace_root` refuses a folder that is itself an add-on package (`workspace_root_is_addon` — choose its parent), `stage_patch` rejects CREATING a top-level `__init__.py`/addon-looking loose `.py` at the root (`workspace_root_layout` — the structured error tells the agent to use `<addon_name>/__init__.py`; editing/deleting existing root files stays allowed), and `_resolve` self-heals the legacy whole-root state (clear+re-infer manifest entrypoint, remove the whole-root symlink only if it resolves to the root, best-effort `addon_utils.disable`; no-op-safe on partially cleaned machines). A commit that CREATES a new top-level ADDON-SHAPED `<pkg>/__init__.py` (bl_info or register/unregister — plain helper packages never steal the entrypoint) auto-activates that package (`activated_entrypoint`, plus `entrypoint_candidates` when several) so the following run_checks installs the new add-on. For the workspace project, `describe` also returns a first-class `addons` array — one `{name, active, installed, enabled, disabled_by_user}` entry per top-level add-on package (names only, never paths; `installed` = our symlink present, `enabled` via `addon_utils.check`, `disabled_by_user` = the explicit stamp); standalone projects have no `addons` key. The workspace menu shows the one relevant Enable/Disable toggle (state read via `addon_utils.check` at menu-open, never per frame) plus Uninstall, all through one `mixar.addon_project_set_enabled` operator. An unlinked first Send is zero-question and proceeds in the SAME action: `ensure_addon_project_ready` auto-creates the default root `~/Mixar Addons` ONLY when nothing was ever saved (`ensure_workspace_root`; structured failures on a file collision AND on a saved-but-unavailable root — an unmounted drive blocks the send rather than silently replacing the saved path), links it, sets the scene props and falls through to `build_project_context` — one first-time INFO notice; the folder picker survives only as "Change Projects Folder…" in the workspace menu, which validates+links FIRST via `adopt_workspace_root` and persists the new root only on success (previous root restored on failure). The workspace-menu enable/disable/uninstall operator acts on the WORKSPACE project explicitly (matching its labels), never on whatever the scene happens to be linked to. For the workspace project, `describe` also ships a static `layout` hint (`WORKSPACE_LAYOUT_RULE` in `constants.py`, same string as the `workspace_root_layout` error) so the agent knows the one-package-per-addon convention BEFORE its first commit. Old per-addon registry entries keep resolving; their stale nested `.mixar` dirs are `IGNORED_PARTS` and never index. Only the machine-local registry/workspace store absolute paths; scene/SSE/backend state is limited to opaque project ID/lease/revision plus explicitly requested relative source — the wire contract is unchanged by the workspace model. Commits are hash/revision guarded, syntax-checked, write-ahead journaled, permission-preserving, and interruption-recoverable. Passing checks (`run_checks(reload_blender=True)`) auto-install a not-yet-enabled add-on: `installer.py` symlinks the entrypoint source into Blender's user addons dir and enables it with `default_set=True` (prefs auto-save persists it; no forced `save_userpref`). Single-segment entrypoints only (dotted ones keep the dry-run lifecycle and return a structured "not auto-installable" result); fails closed on target collisions — a foreign dir/file/symlink is never overwritten; install failures never fail the checks themselves (structured `install` sub-result); unlink never uninstalls. **Platform-portable by contract** (`links.py`, pinned by `tests/test_addon_project_windows.py`): the install link is a symlink where one can be created and a **directory junction** on Windows accounts without SeCreateSymbolicLinkPrivilege (Developer Mode off), which every ownership probe reads through `is_link`/`resolves_to` — `Path.is_symlink()` is False for a junction. A junction keeps the add-on live-editable; a lone single-module add-on has no privilege-free equivalent (a hard link would keep the pre-edit content after an atomic write) and still fails closed with `install_link_failed`. Commits preserve permissions through `os.fchmod` only where it exists — it is Unix-only, and calling it unguarded made EVERY Windows commit fail as a bare `internal_error` — falling back to a path `chmod` and clearing a read-only destination Windows would otherwise refuse to replace. Unexpected exceptions still cross the wire as the path-free `internal_error`, but now print a traceback to the local console. |
| **space_mixie_chat** | Agent chat: WebSocket JSON-RPC + SSE streaming, reconnect-resume (`POST /agent/chat/attach` seq-dedup replay; the "Resume previous task" prompt is offered only when `turn.status` reports the turn `running` or `abandoned` — never for one that ENDED in front of the user. Its replay list deliberately outlives the turn by an hour so a late attach still gets the tail, so the retired `replayable` field made every reconnect in that window announce a finished turn as still running, and because dismissal is local-only it came back on the next reconnect — and `on_connected` fires on any 50s liveness teardown, which a GIL-holding Blender operation causes routinely. Never re-derive "a task is running" from buffer existence. The prompt attaches with the best cursor it has — the carried per-scene cursor, else the `last_seq` `turn.status` reported (parked in `core/turn_resume.py`), and only then `-1`, because content slots stream as `append` and a whole-turn replay doubles every existing bubble's prose; both prompt buttons remove the notice by INDEX in reverse, since `bpy_prop_collection.remove()` takes an int and passing the message raised `TypeError` and left the bubble on screen forever. A replayed question the backend has already answered arrives neutralised — `actions: []`, no `input_type` — so `_apply_input_type_slot` remains the single owner of the AWAITING_INPUT transition; never re-derive "a question is pending" from replayed text), sandboxed script execution, `llm.request` local-LLM relay (backend→client request, deferred response from a `MixarLocalLLMRelay` daemon via `queue_response`; handshake advertises `local_llm`), project/global rules (`core/rules_api.py`), @-mention autocomplete (C++ cursor, Python registry), feedback stars, and the deterministic export lane (FBX/GLB/OBJ/USD): `core/export_preflight.py` resolves the exporter's exact selected/named/scene targets before the `file_save` interrupt and reports applied rotation/scale, non-Armature modifiers, recursively referenced packed images, and Mixar bake readiness; permanent repair preserves Armature modifiers, scopes shared mesh/material data, and is checkpoint-replay idempotent; export destinations stay process-local — the backend only ever sees the opaque `export_destination_selected` resume action, never a path. **Batched choice wizard**: when an `input_required` event carries a `questions` array (2–4 independent multiple-choice questions the agent already knows), the whole set arrives in ONE interrupt and is answered client-side — `core/batched_choice.py` records each click onto the bubble (`batched_questions`/`batched_answers`) and draws the next card, so only the LAST click calls `/agent/input`, with the complete `answers` map plus the originating `interrupt_id` (which keeps parallel pending prompts from being resumed by mistake). Each local card is drawn by REPLAYING the backend's own `content`+`actions` slot event through `slot_processor.apply_event` — never by writing `bubble.content` directly: the C++ chat lays out and draws from the parsed `markdown_segments` metadata behind a layout-cache epoch, and a bare attribute write updates neither, so the previous question stays on screen. The replay omits the `questions` slot. Re-delivery of the same interrupt (reconnect replay, or a still-pending interrupt re-emitted when a later stream leg ends) must be a NO-OP: `store_batch` carries over every answer still valid for the incoming batch instead of wiping them, and a submitted batch is left on the bubble rather than cleared — otherwise the user is dropped back on question one and answered questions reappear. A click on a fully answered batch is swallowed, never dispatched as a stray single answer — as is any in-batch click from a card that is no longer current (recording it would answer the wrong question). Because a re-delivered event's own `content`/`actions` slots draw the backend's FIRST pending question, `slot_processor.apply_event` runs `reconcile_rendered_card` after every `questions` delivery: a batch in progress re-renders its next unanswered card, and a submitted batch re-renders its answer recap (also rendered on successful submit, echoing what was chosen). A failed submit rolls the final answer back and re-renders its card so the last click can be retried. A single-item `questions` array is ignored (it is just a normal choice), and Cancel/`abort` always falls through to the backend. **Message copy (shared with the Agent Bubble — it reuses this region's draw + handlers)**: drag-select + Cmd/Ctrl+C live in the C++ `MIXIE_CHAT_OT_select_text`/`MIXIE_CHAT_OT_copy` operators, but their bindings MUST also exist in the addon keyconfig (`ui/keymap.py`) — the GUI keyconfig preset reload wipes C-registered default-config keymap items (same finding as agent_scene_strip), and without the LEFTMOUSE binding a drag in the bubble fell through to the global `mixar.bubble_header_drag` and moved the window. Hit-testing (`mixie_chat_pos_to_text`) reads the renderer's layout cache — never re-derive bubble geometry, the legacy re-derivation went stale against slot/markdown layouts and killed selection. Selection is SEGMENT-AWARE in markdown bubbles: the draw pass records each rendered text segment's rect/font (`mixie_chat_md_seg_record` → `rt->md_seg_hits`), clicks map against THAT segment's own text/font/wrap (`rt->sel_md_seg` marks which string the byte offsets index; mono BLF wrap for code cards is pixel-exact, rich-text prose uses the 1.15x line height and is approximate), and drag never crosses segments. Code cards measure/draw/select with `BLFWrapMode::HardLimit` (unbreakable tokens like `bpy.context.collection.objects.link` fold at the card edge instead of overflowing it — the mode must match across all three or offsets shear), and always reserve a header row (`code_block_header_height`) for the language label + the Copy button, which is sized from the code font size because the markdown draw path passes scale_factor 1.0 — mapping the raw markdown string over the laid-out bubble put the highlight nowhere near the glyphs. Plain bubbles keep offsets into `layout.copy_text`; both paths wrap via `BLF_string_wrap` with the draw pass's width. A click inside a bubble that hits no selectable text is EATEN (`mixie_chat_pos_in_message_bubble`), never passed through — in the Agent Bubble pass-through reaches the global LEFTMOUSE binding and drags the window. Every markdown code card carries a quiet 'Copy'/'Copied ✔' text button (hover-only pill, `mixie_chat_code_copy.cc`): draw + hit rect share one definition (`mixie_chat_code_chip_draw`, called from `draw_code_block` under a collector the messages pass activates), hits store (message, segment) indices and clicks re-resolve the code text through the parse cache (`markdown_segments_get_cached`, now in `mixie_chat_markdown_parse.cc`) — nothing is allocated per frame |
| **agent_bubble** | Floating chat bubble over the viewport (native windows + GPU draw); shares ConnectionManager/message store with space_mixie_chat. Queue-aware status pill (`ui/header.py:_get_status` → `PillStatus`): reports unified-queue activity ONLY in the otherwise-Idle branch (never masks Disconnected/Reconnecting/Running/Awaiting Input); one active job shows its catalog label + elapsed clock, several show a count ("3 jobs 1:24"); data from `queue_manager.active_queue_activity()` (canonical FeatureQueue singletons, not the `wm.mixie_queue` mirror). Fixed 148px pill width → count caps at `9+`, `format_elapsed_compact` clock, labels over budget degrade to "Generating"; `animate` is False for queue states (the ticking clock is the animation) **Window-state controls are platform-gated** (`constants.py:BUBBLE_WINDOW_CONTROLS_SUPPORTED`, an ALLOWLIST of `darwin`/`win32` — never `!= "win32"`): minimise / restore / expand are native operators built on the `Mixar_Window*` GHOST helpers, which exist only in `GHOST_SystemCocoa.mm` and `GHOST_SystemWin32.cc`. There is no X11 implementation, so on Linux all three `exec` bodies in `space_agent_bubble.cc` (guarded by `#if defined(__APPLE__) || defined(_WIN32)`) are a bare `return OPERATOR_CANCELLED` — and since every call site sits inside the same guard the build links cleanly with no compile-time signal. The header therefore skips the whole traffic-light row (skipped, not left empty — an empty aligned row shifts the centred drag handle) and draws the minimised pill as a plain label; the drag handle and the right-side reconnect / new chat / past chats controls are NOT gated and work everywhere. The four operators in `ui/operators/bubble_close_op.py` gate in `poll()` too, because ESC (`mixar.bubble_close`) and Ctrl/Cmd+Shift+B (`mixar.bubble_toggle_minimise`) are keymap-bound and never go through the header: unguarded, ESC recorded the user-dismissal that mutes the workspace-change autoshow, and the shortcut read CANCELLED-from-minimise as "already minimised", ignored the equally-stubbed restore and returned FINISHED with a "maximized" analytics event for a window that never moved. Pinned by `tests/test_agent_bubble_linux_controls.py`. **Attachments: two units, two files.** The chat's dropbox poll (`mixie_chat_image_drop_poll`) must accept `SPACE_AGENT_BUBBLE` as well as `SPACE_MIXIE_CHAT` — the bubble reuses `mixie_chat_main_region_init` / `mixie_chat_footer_region_init` and so already carries the handlers, leaving the poll as the only thing that silently refused every file dropped on the bubble. And `bubble_force_size_and_refresh` must not put backing pixels into `wmWindow::sizex`: sizex/sizey are LOGICAL POINTS (the screen rect is `sizex * GHOST_GetNativePixelSize()`, see `WM_window_native_pixel_x`) while ScrVert coords and `Mixar_WindowGetContentPixelSize` are BACKING PIXELS. Assigning the backing size straight in made a 400pt/800px bubble claim an 800pt window, so on Retina the area was laid out 1600px wide inside an 800px one — Send and the header's history/rules controls were positioned off-window and the composer ran past the right edge. Attaching an image is the usual trigger, since that is what re-runs the force-size. Pinned by `tests/test_agent_bubble_attachments.py`. Giving Linux working controls means implementing the helpers for X11 (follow the Windows shape — synchronous state change, animation helpers as no-ops), not widening the allowlist. |
| **agent_viewport_lock** | "Agent working" halo + input-block modal, keyed to the mode the *running* turn started in (`mixie_chat_active_turn_mode`), toasts pass through |
| **agent_scene_strip** | Bottom View3D region (C++ `view3d_agent_strip*`) with live tiles of non-active scenes; keymap in addon keyconfig (required for custom C regions) |
| **moodboard** | Reference boards + node canvas (below), catalog-driven generation sidebar (Image Gen, AI Render, Model Gen, Texture Gen, Scene Gen, Character Parts, Retopology, UV Unwrap, Mesh Segment, Auto Rig, Video Gen, World Labs + Queue), turnaround/multi-view image-to-3D, clipboard, scene recon, freehand image annotations, SAM3-guided character components, World Labs Gaussian splats (all below) |
| **director** | Phase-zero camera directing as a viewport mode (below): native C++ View3D rail/gate/popups/timeline over Python-owned operators |
| **hunyuan** | 3D generation enqueue helpers: text/image→3D, retopology (Hunyuan/Tripo engines), UV unwrap, auto-rig (`core/animate_enqueue.py`) |
| **common** | API clients (`common/api/services/`), authenticated content-free UX telemetry (`common/analytics` — event reference in `docs/telemetry-events.md`; the client stamps `x-telemetry-consent` on all HTTP requests and the WS handshake, so the Share Usage Data toggle also governs backend-emitted events like `generation.submitted`), WebSocket infra, notifications, versioning, **self-updates** (below), **job_queue** (below), **generation_params** schema engine, **usage** / account card (below), **network** (OS trust store via `truststore`, explicit proxy export incl. websocket-client, `classify_network_error` → `NetworkFailure` with `NET-*` support codes; operator contract in `docs/enterprise-network.md`) |
| **auth** | OAuth PKCE with native keyring (macOS Keychain, Windows Credential Manager). Browser SSO callback (`core/sso.py`) is a threaded loopback server with a per-connection read timeout — endpoint-security agents connect without sending a request and used to wedge it forever; `SSO_LOGIN_TIMEOUT_S` (300s) covers corporate IdP + MFA; the login operator has a scoped UI watchdog. Transport failures return `failure_kind` + a support-coded message via `common/network` |
| **byok** | Bring-your-own-key provider settings via backend credentials endpoints. Providers: backend catalog (cloud) + client-side OpenRouter, Codex (ChatGPT sub) and **Local (this computer)** — the Local branch (`ui/operators/byok_local_ops.py` + `core/local_provider.py`) offers a managed llama.cpp model (Download/Start/Save against `modules/local_models`) or a custom OpenAI-compatible server (detected-apps dropdown, worker-thread reachability ping); both save through the same `PUT /agent/byok` with optional `base_url`/`supports_vision` fields (omitted for other providers — backwards compatible). **The dialog is card-styled and one-action** (`ui/operators/byok_dialog_ui.py`, drawing only): it renders with the profile card's painters (`layout.mixar_card_label` kinds HEADING/MUTED/SECTION/META/PILL/DIVIDER/DANGER, `layout.mixar_card_button` kinds ACCENT/CARD/DANGER/GHOST — RNA in `rna_ui_api.cc` over `UI_layout_mixar_card_tag_last`/`_style_last_button` in `interface_mixar_section.cc`) plus the `mixar_section`/`mixar_dropdown`/`mixar_input` widgets, all `hasattr`-guarded to stock fallbacks. Every state marks exactly ONE button `active_default=True`, which suppresses the props dialog's automatic OK/Cancel row (`wm_block_dialog_create` skips it when `UI_block_has_active_default_button`; disabled buttons still count, hidden don't) — that killed the redundant Save+OK pair — and gives Return one meaning; dialog-closing buttons (Cancel/Done) are `template_popup_confirm` cancel buttons restyled via `mixar_card_button` (which SETS OR CLEARS the flag — the template grabs it first), so closing runs the operator's `cancel()` secret wipe like Esc. States: IDLE / SAVING / REMOVING / **SAVED** / **REMOVED** / ERROR / CONFIRM_REMOVE — success lands on an explicit recap with a single Done, Remove lives inside the Current Configuration card (`request_remove`, two-step confirm where Keep is the Return default), and Save has **no field-completeness poll**: validation runs in `execute()` and routes to ERROR with an actionable message (poll only guards in-flight SAVING/REMOVING). Fetch ops + the WM cached-state mirror split into `ui/operators/byok_state_ops.py` (500-line rule). Contracts pinned by `tests/test_byok_dialog_ui.py` (one-default-per-state via a fake layout, RNA kind coverage, `MixarCardElement::Count` stays last, the wm_operators.cc suppression guard). |
| **local_models** | Zero-setup local LLM runtime: pinned llama.cpp `llama-server` + curated GGUF downloads (sha256-verified, resumable, size-scaled deadlines), single-`_proc` supervisor (bind-tested 11500–11599 port, `/health` watch, crash counter cap 2, `retry_fallback` → next runtime variant retried once), `llm.request` relay executor (POST-only, loopback/RFC1918/ULA + approved-base match, header allowlists, byte caps), detection of user-run Ollama/LM Studio/oMLX/llama.cpp. `core/orchestrator.py` owns ALL threads/timers/toast (stable id `LOCAL_MODEL_TOAST_ID`) + WM mirrors; `bootstrap/local_models_module.py` resumes a registered managed server ~6 s after start and health-watches it; `shutdown_hooks` + unregister call `stop_all()`; logout stops the server but keeps downloaded files. See module README/ARCHITECTURE |
| **operation_history** | Local JSONL log of agent scripts + curated manual ops; agent queries via `core/tools.py:run_tool`; 15-day prune |
| **scene_graph** | Lazy per-scene agent-readable object graph, queried via `core/tools.run_tool` |
| **onboarding** | First-run GPU-rendered tour cards + highlight overlays. Cards are pure `gpu`/`blf` painted from a `POST_PIXEL` handler with the modal hit-testing named rects — there is **no `UILayout` in the card path**, so a card can never host a Blender widget (`template_list`, `prop`, `operator`); `invoke_props_dialog` was deliberately removed (see the `constants.py` rationale) and a popup over a card would be swallowed by the off-card-click-skips-the-tour rule. Step 7 (second-to-last, before Completion) offers to import the user's Blender add-ons: because the checklist can't live in a card, the tour imports **everything** in one click via `core/plugin_import_bridge.py` and points at Preferences for per-plugin control. Three mechanisms were added to the card engine for it and are reusable — `StepDef.alt_label`/`alt_step` draws a muted secondary pill left of the primary one and branches straight to a named step (the only branch off `continue_step`); `StepDef.primary_action` lets a card whose outcome isn't known until the click (imported vs nothing-found) pick its own next step from a deferred main-thread timer instead of a plain `advance()`; and `StepDef.available` is a predicate that drops a step from the run entirely — step 7 is shown ONLY when a Blender install with user plugins exists. An unavailable step must be walked over in **both** directions (`state._resolve_available`), or Back from the next card lands on a hidden step and dead-ends. Step dots therefore cannot use the static `progress` tuples — `steps.numbered_progress()` walks the live `continue_step` chain so a skipped step can't leave "STEP 7 OF 7" on a six-card tour. `STEP_PLUGIN_IMPORT_NONE` survives only as the landing spot for the Import button's `refresh=True` re-scan disagreeing with the earlier gate (Blender uninstalled mid-tour); it is unreachable in the normal flow. Card copy that depends on runtime data (plugin count, import counts) is built in `card_config.py`, never declared in the step table |
| **plugin_import** | One-click import of the user's existing vanilla-Blender plugins. Mixar's rebranded on-disk identity (`Mixar/5.0`) means a stock Blender install lives beside it under the platform's standard `Blender/<ver>` tree — Mixar reads FROM that and writes INTO its own user tree. `core/discovery.py` finds installed Blender versions per-OS; `core/enumerate.py` scans only the *user config* tree (`scripts/addons/` + `extensions/<repo>/<pkg>/`, all repo dirs incl. `blender_org`) so Blender's bundled plugins are excluded; `core/source_select.py` picks between them and is the **only** entry point callers should use — newest-by-version-number is wrong because Blender creates a version's config dir on first launch, so an empty `5.1` beside a populated `5.0` would make Scan report nothing. It prefers the newest version that actually *has* plugins and separates "no Blender at all" (`None`) from "Blender installed, nothing to import" (`has_plugins == False`), a distinction onboarding's "no Blender found" card depends on. All three are bpy-free and covered by `tests/plugin_import/`. `core/importer.py` copies in (add-ons → `user_resource('SCRIPTS')/addons`; extensions → Mixar's `user_default` repo), refreshes via **`bpy.utils.refresh_script_paths()`** + `preferences.addon_refresh` + the **offline** `extensions.repo_refresh_all` (never the online `repo_sync`), then enables ticked plugins with `addon_utils.enable(default_set=True, persistent=True, handle_error=...)` + `wm.save_userpref()`. **`refresh_script_paths()` is load-bearing and must stay first**: `mixar_addons_dir()` passes `create=True`, so on a fresh profile — exactly the onboarding first-run case, on all three platforms — the destination did not exist at startup, `addon_utils.paths()` skipped it and nothing put it on `sys.path`; `preferences.addon_refresh` only runs `addon_utils.modules_refresh()` (bl_info cache, never `sys.path`), so every legacy add-on copied in fine and then failed to enable with ModuleNotFoundError until a restart. Blender's own `PREFERENCES_OT_addon_install` calls it for the same reason. It only removes/re-adds paths Blender itself tracks, so Mixar's bootstrap `sys.path` inserts are untouched. `addon_utils.enable` never propagates a failure (its default `handle_error` prints a traceback and returns `None`), so the importer passes its own handler — otherwise an incompatible `blender_version_min` or a raising `register()` reaches the checklist as the misleading "add-on not found after import". Idempotent and per-plugin fault-isolated — one bad/incompatible plugin never aborts the batch; extensions whose `blender_manifest.toml` requires a `blender_version_min` above 5.0.0 are reported honestly as enable failures. UI: WM-attached checklist props + UIList + `mixie.scan_blender_plugins` / `mixie.plugin_import_select` / `mixie.import_blender_plugins`. The checklist flow has ONE definition — `ui/plugin_import_drawer.py:draw_plugin_import(layout, context)` — and exactly **two** surfaces exist overall: the **Edit > Preferences > Add-ons** section (`ui/panels/plugin_import_prefs_panel.py`, the only host that renders the drawer) and onboarding's step-7 card, which is a deliberately different presentation (GPU-painted, imports everything in one click) because a card cannot host Blender widgets. There is **no View3D N-panel** — it was removed once Preferences landed; don't reintroduce one. Onboarding's step-7 offer is gated by `steps._has_plugins_to_import`, which is False both when there is nothing to import AND once the import has actually run (`plugin_import_bridge.import_ran()`) — `_resolve_available` walks the predicate in BOTH directions, so this, not `back_step`, is what stops Back from Completion re-offering an import the user already performed. Declining does not count as answered: that user keeps their Back. The drawer stays a standalone module rather than being folded into the panel because the panel reaches it through a `prepend` hook and so has no body of its own. The Preferences host **prepends** onto upstream `USERPREF_PT_addons` rather than registering a sibling `bl_context="addons"` panel (the `privacy_panel.py` pattern): `bl_order` is RNA `PROP_UNSIGNED` and `USERPREF_PT_addons` already sits at the default 0, so a later-registered sibling can only sort *below* the whole scrolling add-on list. `prepend` is the sanctioned hook — upstream's own `addons_core/bl_pkg` appends to that same panel and `_GenericUI` isolates each draw function's exceptions. Since `USERPREF_PT_addons` carries `bl_options={'HIDE_HEADER'}` there is no real header to collapse, so the section draws its own disclosure triangle off `state.show_panel` |
| **workflow** | Zen/Engine dual-mode workspace UI |
| **asset_search** / **mesh_segment** / **texel_density** / **uv_editor** / **space_texture_sets** / **space_mixie** | Asset embedding search; SAM segmentation; texel density; UV workspace; texture set management; Mixie space |
| **testing** | Legacy embedded test suite (explicit opt-in) |

**Batched-choice replay and retry contract:** In-batch clicks are accepted only
for the card that is currently rendered; a stale card click is swallowed so it
cannot answer the wrong question. After every re-delivered `questions` event,
`slot_processor.apply_event` calls `reconcile_rendered_card`: an in-progress
batch redraws its next unanswered card, while a submitted batch redraws the
answer recap that is also shown after a successful submit. If the submit fails,
the final answer is rolled back and its card is redrawn so the user can retry
that last click.

**Retry-continue and parked auto-resume contract (P1-5/P1-6):** the backend's
`turn_actions` chip ("Retry failed tasks") is NOT an interrupt — the graph
already ended, so its click never goes to `/agent/input`. `core/parked_resume.py`
is the ONE sender of the deterministic continuation phrase (`"continue"`, the
exact string the backend's continuation guard matches — never reword or
localize), used by both the chip (via `mixie_chat.select_slot_action`) and the
auto-resume. On transport (re)connect, `on_connected` asks
`POST /agent/parked-turn` for each idle scene with a saved session id; the
BACKEND owns park + tail-size decisions, the client only sends, one-shot per
session per app run (no double resume on transport flaps), fails quiet on any
error, and never resumes over a live turn or a paused question. Pinned by
`tests/test_parked_resume.py`.

**Session-state ownership contract:** `_apply_input_type_slot` is the ONE owner
of the `AWAITING_INPUT` transition — buttons are never evidence that a turn is
paused. Every genuinely paused turn ships its `input_type` in the SAME slot
event as its `actions` (backend `SlotTransformer`, INPUT_REQUIRED case), and
`apply_event` applies input_type first, so the actions slot has nothing to add;
but buttons ALSO ride events where the graph has already ended — the post-turn
retry chip (`turn_actions`, which carries no `input_type` by contract), the
credits-upgrade CTA, the turn-resume prompt, and the locally replayed
batched-choice cards. `_apply_actions_slot` used to derive the state from the
presence of buttons, which flipped those into `AWAITING_INPUT`; SSE-complete
deliberately refuses to reset that state (`queue_processor`), so the pill
stranded on "Awaiting Input", `finalize_turn`/history/lane-sweep never ran, the
next typed message was routed to `/agent/input` as an answer to a question that
did not exist, and the retry chip's own IDLE-only handler rejected the click the
chip exists to make. The fallback existed because `confirm` was missing from the
input_type allowlist — keep that list complete (`text`, `choice`, `confirm`,
`approval`, `file_save`, `file_open`) rather than re-deriving state from
buttons. Pinned by `tests/test_slot_state_ownership.py`.

**Agent WebSocket reconnect contract:** the JSON-RPC client
(`space_mixie_chat/core/jsonrpc_client.py`) reconnects by itself for as long as
the backend is unreachable and again once it is back. The ONLY thing that stops
the loop is a confirmed auth rejection whose token refresh is not retryable
(refresh token rejected or missing — the user must log in again), reported to
`connection_manager` as `DISCONNECT_REASON_AUTH_FAILED`. Frames are read
through `core/jsonrpc_frames.py` (`recv_data(control_frame=True)`), because
websocket-client's `recv()` folds every control frame into `""`: a 4001 auth
close, a 1012 restart, a 1011 Redis-registration failure and a protocol ping
were indistinguishable, so every handshake failure (a 10 s timeout on a cold
backend included) was booked as an auth failure, and three in a row — about
7 s of backoff, exactly the window a restarting backend produces — cleared
`_running` for good; the pill showed "Reconnecting" through the outage and
nothing ever restarted the loop. Close 4001 (or a `NOT_AUTHENTICATED`
handshake reply, or HTTP 401/403 on the upgrade) is now the only auth
signal; any other close, timeout or malformed reply is transient and retries
on the normal exponential backoff. After an auth rejection the next attempt
refreshes the token first; a retryable refresh failure (transport, 5xx — a
backend mid-restart can answer 4001 while its DB is still down) keeps
retrying at the auth cadence (30 s, then 60 s) and never stops. A server ping
now counts as traffic for `is_transport_live`. Pinned by
`tests/test_ws_reconnect_after_backend_restart.py`.

**Render-job contract (a render never blocks the agent):** the agent's final
render (`mixie_chat.agent_final_render`) is fire-and-forget on Blender's WM job
thread (`render.render` INVOKE_DEFAULT → `screen_render_invoke` → `WM_jobs_start`);
the job evaluates its OWN depsgraph, so the agent keeps running sandbox scripts
and the user keeps working while it goes — the same contract a user's F12 has
with Lock Interface off (Blender's default). 3.4.2 briefly HELD every script in
`main_thread_executor` while `bpy.app.is_job_running("RENDER")` was true and
failed it after 20 s, and forced `render.use_lock_interface` on for the job.
The hold stalled the whole turn (the verification script after every render,
and any message the user typed) and the lock froze every UI handler, and no
crash report ever showed a render-thread frame — both are removed and pinned
absent by `tests/test_render_job_guard.py`. Do not reintroduce a render gate
on the executor; the operator leaves `use_lock_interface` exactly as the user
has it. The only render-thread rule that stands: `render_complete`/`render_cancel`
handlers fire ON the job thread (`RE_RenderFrame`), so the operator's handlers
only register a one-shot timer and `_finalize` (save, moodboard import, settings
restore) runs on the main thread. The splat path (`splat_render_camera.py`) is a
DIFFERENT contract and keeps its forced Lock Interface: it mutates IDs from a
frame handler during the render. Full write-up, the 3.4.2 → 3.4.4 history, and
the pinned test list: `docs/render-job-contract.md`.
Two sibling rules from the same hunt: **`on_connected` runs on the WebSocket
thread**, so anything that walks `bpy.data` (the orphaned-turn check,
`check_orphaned_turns`) reaches it through `run_on_main_thread` — a reconnect
fires on every 50 s liveness teardown a GIL-holding script causes, exactly
while the main thread is adding and removing lane scenes, and iterating that
ListBase concurrently is a segfault; the connector sidecar's `_instance()`
reads (and lazily WRITES) `wm.mixie_instance_id` under `_run_on_main` for the
same reason. And **the offscreen scene render encodes its PNG in pure Python**
(`scene_render_ops.encode_rgba_png`): its deferred path runs inside a VIEW_3D
POST_PIXEL draw callback, where creating/saving/removing a `bpy.data.images`
datablock (the previous encoder) is an ID free mid-draw. Bundled procedural
material scripts snapshot `list(tree.nodes)` before clearing the tree — the
live-collection remove-while-iterating idiom `sandbox_transform` strips from
agent scripts was still present in seven first-party ones.

**Native crash-class rules from the same audit (3.4.2):** the Agent Bubble's
footer `layout`/`draw` callbacks never resize the window inline — a region
draw pass has the bubble's framebuffer bound and is iterating
`area->regionbase`, so `Mixar_WindowForceSize` + `ED_screen_refresh` from
inside it re-enter region init for the region on the stack, recompute every
`winrct` under a stale viewport and resize the GL window mid-present. They
call `agent_bubble_request_resize` (pending size + `NC_WINDOW` notifier) and
`agent_bubble_footer_region_listener` applies it from the event loop through
`bubble_apply_window_size(C=nullptr, …)`, which only tags `screen->do_refresh`
so `ED_screen_ensure_updated` runs the refresh in the same pass; operator exec
keeps the immediate form. Every fixed-buffer slot string read in
`mixie_chat_slots.cc` goes through `read_rna_string_bounded` — a
`StringProperty(maxlen=N)` registers maxlength N + 1, so a raw
`RNA_property_string_get` into `char[N]` is an off-by-one, and `local_path`
had no `maxlen` at all (now 1024, mirroring `ImageSlotData`). Both chat
spaces null `runtime` in `blend_read_data` (never trust a pointer read from
disk), the Director timeline region has an `exit` that removes its static
playback timer before `wm_window_free` frees it, and `mixie_chat_free_runtime`
calls `mixie_chat_code_hits_forget` so the code-copy collector cannot append
into a freed runtime.

**Chat mode enum contract:** `scene.mixie_chat_mode` (`chat_props.py`) is the
ONE list every mode dropdown enumerates — the C++ chat footer, the agent
bubble's footer panel and the bubble menu all bind that property — so an
unlisted item is hidden everywhere at once. Retired values are never reused:
2 was the legacy ASK mode, 4 was **LIBRARY**, which is no longer offered.
Unlisting is the whole mechanism: assigning a missing identifier raises, the
quick-prompt enum and `chat_special_ops`' allowlist carry no LIBRARY, and a
.blend saved in the retired mode loads out-of-range and is reset to `AGENT` by
`core/file_handlers.py`'s persisted-enum sanitizer (which exists because bpy
otherwise logs "matches no enum" on every footer redraw). `core/library_browse.py`
is left intact and fully dormant — every entry point is gated on the mode — so
restoring the feature is just re-listing the item. Pinned by
`tests/test_library_mode_retired.py`.

**Chat attachment → moodboard contract:** attaching an image in the chat also
puts it on the scene's moodboard. `space_mixie_chat/core/attachment_board_sync.py`
is the ONE mirror — every path that appends to `mixie_chat_pending_attachments`
calls `mirror_attachment_to_moodboard` (file picker, blend-data picker,
clipboard paste, viewport capture, region snip); `moodboard/core/chat_sync.py`
is deliberately NOT one of them, since it mirrors the board *into* the composer
and its images are boarded already (its attachments carry `is_moodboard`, which
`mirror_attachment` skips). Boarded items are added **unselected** — a selected
board item is synced straight back into `pending_attachments` and would show a
second pill for the image the user just attached. **Unselected is not enough
on its own**: the user can select the boarded copy later, and `chat_sync` used to
de-dupe only against BLEND_DATA names, so a dropped `FILE` image (its board twin
is a packed datablock that keeps the dropped path in `image.filepath`) got a
second, moodboard-flagged pill in the bubble the moment its board copy was
selected. `moodboard/core/chat_sync_dedupe.py` is now the ONE identity rule for
"this pill already shows that board image" — BLEND_DATA by name, FILE by
normalized file path — used by the board→composer sync, by the X button
(`deselect_moodboard_image_for_attachment`: removing the FILE pill also releases
the board selection it stood for, or the next poll would re-attach it), and by
the file attach (`attachment_board_sync.find_attachment_for_file`: re-dropping a
file whose board pill is up is a no-op). Pinned by
`tests/test_chat_attachment_dedupe.py`. `FILE` attachments go through
the moodboard's own `media_import.load_media_file_to_board` (moved out of
`ui/operators/image_ops.py` so non-UI callers need no operator import), which
packs stills so a paste/screenshot living in `bpy.app.tempdir` survives cleanup;
`BLEND_DATA` ones are packed then boarded via `add_packed_image_to_board`. Both
de-dupe against what is already on the board, and the whole mirror is
best-effort — a boarding failure never blocks the attach. Pinned by
`tests/test_chat_attachment_boarding.py`.

**Chat attachment compression contract:** every outgoing chat attachment is
downscaled and JPEG re-encoded BEFORE it goes on the wire —
`space_mixie_chat/core/attachment_compression.py`, reached through the ONE
encode entry point `core/image_utils.encode_attachment_for_upload(path, source)`,
which returns `(base64, mime)` so the declared mime always describes the bytes
actually sent (a mime guessed from the source extension mis-declares a
re-encoded JPEG, and providers reject a declared-vs-actual mismatch with a
400). Targets mirror the backend's `IMAGE_MAX_EDGE_PX` / `IMAGE_JPEG_QUALITY`
(1568 px longest edge, q85) so the backend's own pass sees no gain and keeps
our bytes; drift there means every attachment is re-encoded twice. Before this
the chat was the ONE upload path in the client that never compressed — every
other one goes through `common/utils/image_utils.compress_for_service` — so
`FILE` uploaded the original file bytes (a 12 MP phone photo: ~5.8 MB base64)
and `BLEND_DATA` (moodboard-origin, paste, blend picker) built a
full-resolution RGBA PNG at ~47 MB base64, which **overshot the backend's raw
ceiling and was dropped before its compression could run** — the agent then
answered as if no image had been sent.
Rules: the byte-level helpers are deliberately `bpy`-free so `FILE` can run on
the encoder thread pool; only `compress_blend_image_for_chat` touches
`bpy.data` and MUST stay on the main thread. It prefers the image's ENCODED
source (packed bytes, else the file on disk) over `image.pixels` — a 12 MP
`foreach_get` is a 195 MB float buffer plus a multi-second PNG encode — but
only when the image is not `is_dirty`, since unsaved pixel edits never reach
those bytes; generated images fall back to the pixel path through the shared
`common/utils/image_utils.image_to_rgba_array` (one definition, so a compressed
upload carries exactly the pixels the PNG upload would have). `MAX_DECODE_PIXELS`,
not the byte count, is the decompression-bomb guard (a few-KB PNG can declare a
gigapixel canvas), and `draft()` lets libjpeg decode straight to a reduced
scale. EXIF orientation is applied and stripped — iPhone photos are stored
landscape with an orientation tag, and stripping stops the backend rotating
twice. Alpha flattens onto **white** (PIL's bare `convert("RGB")` composites
onto black, turning a dark-foreground cutout into a near-black frame). A
re-encode is only taken when it saves `MIN_COMPRESSION_GAIN`, EXCEPT for a
format no provider accepts (`.bmp`/`.tiff` were declared as `image/bmp` and
rejected outright — those always convert). Compression failing is never fatal:
the original bytes go up exactly as before. Generation quality is untouched —
image-to-3D and friends read the full-resolution `bpy.data.images` entry via
`attachment_names`/`image_name`, never this data URL. `MAX_IMAGE_SIZE_MB` is
the SOURCE-file cap only (25 MB; at 10 MB it rejected ordinary 48 MP phone
photos outright), and one attachment failing to encode skips that attachment
instead of wiping the whole set. Pinned by
`tests/test_chat_attachment_compression.py`.

**Chat paste contract:** Ctrl/Cmd+V has to reach the composer whether or not
it holds text-edit focus, and there are three operators because those are two
different insertion points.
`mixie_chat.paste_image` is image-only and MUST keep returning `CANCELLED`
for a clipboard with no image — the inline hook in `interface_handlers.cc`
calls it first while the composer is in edit mode and, on `CANCELLED`, runs
its own `ui_textedit_copypaste` so the text lands at the caret. Never give it
a text fallback. `mixie_chat.paste` is what every plain-chord KEYMAP binds
(`space_mixie_chat.cc`, `space_agent_bubble.cc`, and the addon keyconfig in
`space_mixie_chat/ui/keymap.py`): image first, then `append_clipboard_text_to_input`.
That binding is the whole fix — the keymap chord used to point at
`paste_image`, so a text paste arriving there was dropped in silence, and the
keymap chord is the ONLY path once the composer is out of edit mode.
`WINDEACTIVATE` exits text editing and nothing re-activates the button, so
"out of edit mode" is the state after any focus change — including the state
an external dictation tool (Wispr Flow and friends) leaves behind when it puts
its transcript on the clipboard and injects the chord. In the Agent Bubble,
whose window hides on app deactivation, that was every single paste.
The binding lives in the ADDON keyconfig for the usual reason (the GUI
keyconfig preset reload wipes C-registered default-config items) and is
registered twice, plain and with an extra Ctrl/Cmd, because those tools inject
the chord while their own push-to-talk modifier is still physically held and
Blender matches keymap modifiers exactly. `ui_textedit_clipboard_modifier_match`
relaxes the in-field gate the same way for the two chat spaces only — Shift
and Alt stay excluded, so Ctrl/Cmd+Shift+V remains the explicit image chord and
every other Blender text field keeps the stock exact-match test. Pasted text is
normalized first: CRLF to `\n`, and the `\x1F` submit marker stripped, or a
clipboard ending in one would send the message mid-paste. Pinned by
`tests/test_chat_paste.py`.

## Moodboard Canvas, Inference Graph & Video

- **Canvas**: theme-independent pure black with a sparse neutral-gray dot grid fixed in *canvas* space (zoom in → fewer/larger dots). Dots are filled discs, not GPU point primitives (subpixel Moiré), and fade out as their projected diameter approaches one pixel.
- **Media**: items may reference still-image *or movie* `bpy.types.Image` datablocks. Movies stay linked to the source file (Blender cannot pack movies), are copied/exported without re-encoding, and expose stream metadata via `moodboard/core/media_utils.py`. Playback is runtime-only (centered play/pause affordance or double-click, native frame rate, narrow redraw timer); a pass-through mouse-move handler stops it when the pointer leaves the tile. Image gen, masking/crop, system clipboard, chat attachments and image-to-3D deliberately filter movies out — those services are still-only.
- **Inference graph**: persistent per-scene node graph on the canvas (image/video/3D blocks, stable ids, saved typed links, node-editor Bézier drawing). Prompt/model/catalog schema render in a screen-space toolbar above the selected block; a draft block whose controls are hidden always echoes its prompt or a hint rather than drawing an empty card. Blocks expose backend-typed media inputs plus one `+` output handle (never one socket per scalar param); repeatable inputs grow one empty socket at a time up to the backend limit; links are rejected on type/capacity/occupancy/duplicate/cycle failure. Generated media are owned by their block and released with it; uploaded media stay independent. A card whose image datablock was purged reports no output type — it cannot seed links or continuations, and its saved links are pruned on the next schema sync; continuation creation is atomic (a failed immediate wiring, e.g. catalog still loading, rolls the half-created card back — no orphan). A producer whose result stands beside the card (multi-output Image Gen, Mask Detail) feeds downstream through its most recently linked output; a rejected re-run of a QUEUED/RUNNING block reports the clash without downgrading the live job to FAILED. Node services/models/choices/bounds/`visible_if` project from the same backend catalog as the sidebar.
- **Every released noodle resolves to something** (`moodboard_graph_link_release`, split into `mixie_moodboard_ops_graph_link.cc` — the modal only frees the drag data and delegates): a drag from the `+` output handle ends on an input socket (connect), on an action card's BODY (connect to its first free compatible input — the C++ sends an empty `to_socket`, which `MIXIE_OT_moodboard_connect_nodes` reads as "whichever input fits"), or on open canvas (the `MIXIE_MT_moodboard_output_menu` continuation menu, the same one the `+` handle opens on a plain click). Dropping back on the source node, or onto a media/text/asset card that owns no inputs, cancels quietly. Before this, a dragged release just returned `OPERATOR_CANCELLED`, so the gesture that most clearly says "continue from here" did nothing. **The drop point travels through the scene, not the operator call**: `WM_OT_call_menu` builds the menu's buttons in Python, so C++ stamps the transient `mixie_moodboard_link_drop_active/_x/_y` scene properties (`SKIP_SAVE` — never serialized) and the menu forwards them to `mixie.moodboard_create_connected_action` as `use_drop_position`/`drop_x`/`drop_y`, all three `SKIP_SAVE` because this REGISTER operator would otherwise re-apply one drop's coordinates to every later menu entry. `create_connected_action(drop_position=...)` then wins over the source-relative placement (left edge at the cursor, centred on it vertically). Every other entry point that can open a create-node menu (output-handle drag start, right-click context menu) CLEARS the flag — the handle's own coordinates sit on the source card's edge and would spawn the new node on top of it. Pinned by `tests/moodboard/test_node_link_drop.py`.
- **Node controls are C++-drawn screen-space overlays** (`mixie_draw_moodboard_node_ui.cc:add_action_toolbar`): the SELECTED node gets a vertical Mode/Model/params panel docked LEFT of the card (clamped on-screen, one full-width row per control, all metrics × `UI_SCALE_FAC` — fixed pixel rows clipped every label on high-DPI) plus the in-tile prompt + Generate; both are size-gated behind `MOODBOARD_GRAPH_CONTROLS_MIN_PX_*`, and the graph pass's centered draft/state hints share that ONE `controls_visible` gate so exactly one of the two draws in any spot. While QUEUED/RUNNING the tile draws NO prompt/Generate (the glow + "Generating..." hint own it — a disabled prompt used to draw straight over that text); the one in-tile action is an enabled **Cancel**. Terminal states with a result get an **Edit & Run Again** panel row above Reset. FAILED nodes render `node.error` (buffer pair `GRAPH_ERROR_MAXLEN` ↔ `MIXIE_GRAPH_ERROR_BUF`) — centered in an empty tile, floated above the card when the retry controls occupy it. **Enter submits the thing that owns the prompt** (`interface_handlers.cc`): a canvas node prompt (owner struct has `node_id`) runs `MIXIE_OT_moodboard_run_action_node` with the owning node's id EXPLICITLY (a prop-less call re-applies REGISTER last-used props and re-ran whichever node Generate last touched; `run_action_node`/`reset_node_params`/`cancel_action_node` keep `node_id` `SKIP_SAVE` for the same reason), and an N-panel tab prompt (UI region, owner without `node_id`) dispatches `mixie.moodboard_prompt_generate` with the owner PropertyGroup's RNA identifier — `core/prompt_submit.py` resolves the tab's generate operator through the SAME footer tables the drawers use (`_MODEL_GEN_FOOTER` / `_TEXTURE_GEN_FOOTER`), so Enter can never submit through a different operator than the visible Generate button. Every prompt-owning tab class must have a dispatch entry, and popup dialogs (TEMP regions) keep native Enter — pinned by `tests/moodboard/test_prompt_enter_generate.py`.
- **Socket language** (pinned by `tests/moodboard/test_node_ui_polish.py`): sockets are canvas-unit discs on a dark backplate, type-colored from the socket's OWN `accepted_types` (IMAGE amber, VIDEO blue, MESH green, IMAGE+VIDEO violet; unknown degrades to neutral) — a hollow ring while EMPTY (brighter/thicker when required), filled once CONNECTED (occupancy from the frame cache's `occupied_inputs`); a selected node draws each socket's label beside it, skipped when zoom makes 13px canvas text sub-legible. The output handle takes the node's OUTPUT type color via the ORDER-PINNED C++ `ACTION_OUTPUT_KINDS` table (must mirror `ACTION_TYPES` × `node_schema`'s output map — the enum persists as an index); media handles read IMAGE/VIDEO off `image->source`, asset nodes are MESH. Radii are canvas units, so `region_socket_hit` converts through the view scale with a pixel floor — the old fixed pixel radius left a zoomed-in socket's rim unclickable. Id-less media (a board saved before the id migration) exposes NO output handle: a hit would mint a link with an empty `from_node_id`.
- **Graph interaction**: node moves apply the shared `MOODBOARD_DRAG_THRESHOLD_PX` (a 1px click wobble is a click, not a nudge); Shift (and Cmd/Ctrl) click TOGGLES a card in the selection — the graph keymap item precedes the media one for the same binding and passes through off-card, so media extend keeps working. Right-click on a QUEUED/RUNNING node offers **Cancel Generation** instead of a Run item that could only report "already running"; `mixie.moodboard_cancel_action_node` resolves the live job by `graph_node_id` across `all_queues()` (`node_job_bridge.cancel_node_job` — the node's stored `job_id` flips to the backend id mid-flight, so it cannot address the queue), and deleting a node best-effort-cancels the in-flight job that could no longer deliver into it.
- **Graph draw cost**: ONE `MoodboardGraphCache` per frame, built in `mixie_draw_moodboard_mode` and passed to the links/nodes/controls passes — each pass building its own re-acquired every image's ImBuf several times per redraw; the glow pulse pump runs at 15 fps (`node_job_bridge._PULSE_INTERVAL_S`), visually smooth for its ~2.9s alpha breathe at half the repaint cost of 30.
- **Generating feedback + agent visibility**: a QUEUED/RUNNING block draws a pulsing green glow (`draw_running_glow`, phase from `BLI_time_now_seconds()`), animated by a self-gating `bpy.app.timers` pump (`node_job_bridge.ensure_pulse_timer`, started from the `sync_graph_jobs` queue listener, unregistered once no node is generating — discrete job-state edges alone can't animate it). Selecting an inference block surfaces its generated still to the agent like a selected upload: `chat_sync._collect_selected_image_names` also walks `mixie_moodboard_action_nodes` and adds each selected node's non-movie `preview_image` (video/3D previews skipped — attachments are still-only).
- **Graph safety contracts** (pinned by `tests/moodboard/test_node_graph_hardening.py`): every graph string the C++ canvas reads declares a `GRAPH_*_MAXLEN` strictly below its `MIXIE_GRAPH_*_BUF` stack buffer, and reads go through `mixie_rna_string_get_clamped` (`RNA_string_get` is strcpy-shaped; `maxlen` is only enforced on assignment). A node's service/model come from the saved `service_key_id`/`model_slug` strings, **never** the dynamic `EnumProperty` dropdowns (an enum persists as an index, so it repoints after a catalog reorder or reads `LOADING` pre-fetch; `SKIP_SAVE` does not help). Link draw and hit-testing share one `moodboard_graph_cache_build` pass; the drag preview keys on `scene->id.session_uid`, not a static `Scene *`; `media_item_by_id` is read-only (id migration runs from the poll tick / `load_post`, not a menu draw).
- **Node-owned media are never `selected`**: generated media carry `embedded_node_id` and are excluded from `moodboard_find_image_under_mouse`, so every seam that makes an uploaded movie playable needs a node-aware counterpart (draw overlay, `graph_select_invoke` toggling playback *before* installing the move modal, `hovered_video_index_from_event`) — all keyed on the `mixie_moodboard_images` index via `moodboard_find_node_preview_video_under_mouse`, with one definition of the preview rect (`moodboard_graph_node_preview_bounds`). `g_video_playback` is keyed on `Image *` and pruned against `bmain->images` (deleting a node frees its movie). Selection-driven actions likewise resolve through the owning node: `media_utils.selected_exportable_media()` is the one definition, shared by the context menu and `mixie.moodboard_export_images` — deliberately read-only actions only (crop/rotate/flip stay on direct selection).
- **Board enumeration for the agent** (`moodboard/core/moodboard_enumeration.py`, re-exported from `moodboard_utils`): the ONE definition of "what is on the board", shared by the selection operators and the backend agent tool's script. `mixie_moodboard_images` is APPEND-ordered, so `list_moodboard_images` enumerates NEWEST FIRST and its `limit` keeps the newest (`total`/`truncated` report the rest) — a head-cut returned the oldest and hid every fresh generation. `since_image_name` anchors on board POSITION, never `mixar_created_at_iso` (a .blend predating that property has none), and an unresolved anchor comes back as `since_resolved: False` instead of silently listing everything. Each entry carries `media_type` (stills and movies share `bpy.types.Image`, and image gen / image-to-3D are still-only), `selected`, `embedded_node_id`, and the turnaround markers — `turnaround_group` is "companion view of", so the frontal image carries `turnaround_main_group` instead, and it is the only member a multi-view job may be submitted with. Every new-item path stamps `mixar_created_at_iso` via `moodboard_utils.stamp_moodboard_item_added` (called from `place_new_moodboard_item`, plus the duplicate operator); only generated images used to be stamped, so everything the user added sorted as ageless.
- **Video Gen** is catalog-only (no offline fallback): availability, models, params and reference limits come from the backend seed and fail closed when missing/malformed. Stills are compressed, movie files stream through `POST /job-queue/uploads/{image|video}` (no base64 copies), duration is the backend-parsed value, and `video_gen` submits through the unified queue; completed videos move from queue temp storage into persistent Mixar storage before joining the originating scene's moodboard. The two submit surfaces (sidebar drawer + graph node) share ONE reference-input validator (`video_generation_catalog.build_video_reference_inputs`/`build_image_reference_inputs`, compressor injected so the caps are standalone-tested), and the source-availability probe behind the drawer's redraw hint is TTL-cached (2s — the drawer redraws at the 15 fps node pulse) while submit paths pass `fresh=True` and always re-stat.

## Director (`modules/director/`)

Phase-zero camera directing as a mode-level viewport experience. The native C++ View3D layer (`view3d_director_{state,overlay,overlay_frame,timeline*,popup*}.cc`) only *reads* registered Director RNA and *invokes* Python operators — behavior has exactly one owner, and the module registers **no** Python panel or popover.

- **Data model**: `scene.mixar_director` holds Shot records referencing native Scene/Camera data. Sparse user-facing Keyframes live in `beats` (stable ids, frames, packed stills) while **native camera transform/rotation/lens keys stay spatial truth**. Director preserves each camera's native rotation mode; complete Euler F-curve triplets are continuity-filtered chronologically with their Bezier handles after capture/deletion and before preview, locking, or guide rendering, while partial or misaligned triplets fail closed. Locking preserves the compiled `snapshot_json`; further edits go into a new child take. Manifest is provider-neutral `mixar.camera_direction.v1`. **Capturing a keyframe no longer auto-boards its still** — `pack_still_image` packs it into the blend and stores it on `beat.image`; stills reach the moodboard ONLY through the explicit Export (`send_keyframes_to_board`), which lays them out as a loose centered-grid CLUSTER (via `add_packed_image_to_board(anchor=...)`), never a formal Moodboard group — rendered guides land as plain board items too (the old shot-named `get_or_create_group_index` grouping was removed).
- **Surface**: a 3-button rail (Shots · Moves · Camera, + Animation for characters) of native block popups, the live camera gate (lens in **millimetres, never FOV degrees**, aspect, timing, Navigate — a text-only button living ONLY on the gate — movable frame), and a bottom timeline dock — an `RGN_TYPE_CHANNELS` region, **not** `RGN_TYPE_FOOTER` (Blender hard-clamps footers to one header row); first footer-based builds migrate during View3D init. A single combined **Export to Moodboard** native block popup (`view3d_director_popup_render.cc`, replacing the old separate Shot Renders / Moodboard / Video Gen cluster — the Video Gen button was removed) exports keyframe stills (`mixar.director_send_keyframes`) and/or rendered Beauty/Clay/Depth guides (`mixar.director_render_videos`); it stays `UI_BLOCK_KEEP_OPEN` (kind selection is multi-select) and dismisses via an explicit `UI_popup_menu_retval_set(UI_RETURN_OK)`. The Director toggle sits in the topbar beside the Engine/Zen switch — redraws must also tag `Window.global_areas`.
- **Timeline keyframe drag**: every handle on the strip is draggable, including the first and last. `sync_view` auto-fits only on shot identity or beat-count changes — never when the first/last frame is retimed — and `begin_beat_drag` pins `view_user_modified` like strip drag. A handle whose centre sits on the view edge stays hittable; overlapping handles hit-test newest-first. Pinned by `tests/director/test_timeline_drag.py`.
- **Deletion has three entry points and they must agree**: the strip menu, X/Del/Backspace over the timeline (the `mixar.director_block_input` guard never sees keys over the CHANNELS region, so the timeline owns its own deletion), and native Dope Sheet/Timeline key deletion reconciled by `core/beat_sync.py` (depsgraph handler *detects* a genuine drop in key count — a MOVE keeps the count — a debounce timer *mutates*, because editing scene data inside `depsgraph_update_post` is unsafe). `beat_sync` reconciles **both directions**: keys inserted through the native timeline (I-key, native auto-keying, pasted curves) are *adopted* as beats of the active draft shot on count growth or when a shot comes freshly under watch — adopted beats carry no packed still, and frames already claimed by any shot sharing the camera stay put (takes/split shots share one camera timeline). Directing entry and shot/camera switches cause **no depsgraph tick**, so they call `beat_sync.request_reconcile()` explicitly — otherwise an already-keyed camera keeps an empty strip until an unrelated edit ticks the watcher. Removing the last beat or the last shot referencing a camera calls `purge_camera_animation` (transform/lens F-curves + handheld modifiers) — per-frame key deletion misses stray/hand-authored keys; `camera_shared_elsewhere` keeps motion alive while another take still directs that camera.
- **Input guards**: each `mixar.director_block_input` item must live in the keymap Blender dispatches **first** for that key (View3D walks WINDOW handlers head→tail: mode keymaps → "3D View Generic" → "3D View"; addon items are prepended only within their own keymap). G/R/S/X/Del guards sit in addon "Object Mode", N/T in "3D View Generic", Shift+S in "3D View". `F` capture lives in the addon "3D View" keymap because GUI keyconfig reload empties C-registered keymaps.
- **Navigate** (`MIXAR_OT_director_navigate`) is a modal *supervisor* around native `view3d.walk` — its handler is installed after walk starts, so it sees events first: Esc snapshots the pose before walk's native CANCEL reverts it and re-applies it once walk dies (stop in place, keep the framing), RMB keeps native revert; every exit warps the cursor back to region center and a green reticle draws `POST_PIXEL`. **Fix Z** (`state.level_horizon`) levels roll when Navigate starts.
- **Auto Key** (`core/auto_key.py` + `ui/auto_key_watch.py`): walk auto-captures on exit when the pose changed; Precise edits use a depsgraph handler + 0.8s stillness debounce that **rebaselines on frame changes** so scrubbing/playback never capture, and `mark_captured` pose signatures prevent double-keying.
- **Motion**: camera move presets (`core/camera_moves.py`) all funnel through the ordinary `capture_beat` flow, pivoting on `interest_distance`. **Handheld is deliberately not a preset** — jitter can't be sparse-keyframed, so `core/handheld.py` applies named noise F-modifiers to the camera curves (captured keys stay clean; previews/guides/manifest sampling carry the drift). Character presets (`core/animation_presets.py`) are blocking-level object keys, not limb animation.
- **Trajectory overlay** (`ui/trajectory_overlay.py` + `core/trajectory.py`): Python `POST_VIEW` GPU draw of the active shot's path, sampled by evaluating location F-curves via `anim_curves` — **never** `scene.frame_set` scrubbing (that re-evaluates the depsgraph per sample); ≤256 points cached behind an animation signature, only the playhead marker recomputes.
- **Renders** (`core/render_outputs.py` / `render_passes.py`): passes render asynchronously across the first-to-last keyframe, polling Blender's render-job state between passes, and every touched scene/render/compositor property is snapshotted and restored. Blender 5 output requires switching `image_settings.media_type` to `VIDEO` before `FFMPEG` (and to `IMAGE` before `PNG`, restoring media_type *before* the saved format — legacy FFMPEG scenes otherwise reject PNG); movies move from temp output into persistent Mixar storage before moodboard insertion. **Keyframe stills in splat scenes go through a real EEVEE render, not `render.opengl`** (`capture.py:_render_splat_still`): the KIRI proxy never draws in an OpenGL render, the splat mesh is eye-hidden, and the `splat_render_camera` handlers that push camera matrices into the GN sockets fire only for real renders — a viewport capture comes out blank.
- `MIXAR_OT_director_pick_camera` switches to the newest take already using that camera or creates a new Shot — it must **never** reassign the active Shot's camera and collapse two camera timelines. Active-shot changes keep `scene.camera`, camera view, preview range **and object selection** in sync (`viewport.select_camera_object` — called from deliberate camera *switches* and session entry only, never from `enter_camera_view`, which every capture re-enters and must not steal the selection from character Animation flows). Video handoff stays catalog-limited and model-neutral.

## World Labs & Gaussian Splats

Gaussian-splat environments, from the backend `world_labs` job or a local file, rendered through a vendored KIRI addon. Splats are the Director-flow path for placing cameras/characters inside a captured environment.

- **Vendored addon**: `src/scripts/addons_core/kiri_3dgs_render` — KIRI 3DGS Render v4.1.5. It must live in `addons_core`, **not** `addons`: Blender maps the bundled scripts dir to `addons_core`. Vendored WITHOUT its extension wheels (open3d/scipy/dash, ~1 GB; availability-guarded, never needed by import or render) but WITH `assets/3DGS Render APPEND V4.blend` — the geometry-nodes group + material the import operator appends, release-zip-only upstream, vendored as a lossless compressed resave (190→62 MB). See the vendored `README.mixar.md`.
- **Backend path**: the World Labs tab (`MIXIE_PT_gen_world_labs`, `_draw_world_labs`) generates a 3D world from text/image via the `world_labs` job (backend `adapters/worldlabs.py` on the job_queue platform + seed migration `b5d7e3f1a2c9`). Catalog-only, following the AI Render pattern — hidden until the catalog publishes an enabled `world_labs` service/model.
- **SPZ → PLY** (`moodboard/core/world_labs_spz.py`): pure Python, numpy-only, SPZ v2/v3 gzip → 3DGS PLY. RUB→RDF conversion rotates all supported degree 1–4 spherical-harmonic coefficients with the geometry before writing KIRI's channel-major PLY fields. SH0 inputs get a zero degree-1 `f_rest` block because KIRI's importer hard-requires `f_rest_0`.
- **Import** (`moodboard/core/world_labs_importer.py`) into a `WorldLabs_*` collection: splat +90°X orient, collider Rx180 reconcile + robust percentile ground/centre, KIRI render proxy built LAST in the final pose. The proxy renders while the point-cloud mesh and collider stay hidden — the splat mesh only *eye*-hidden so its geo-nodes still evaluate.
- **Orientation is +90°X for CONVERTED files and −90°X for raw 3DGS `.ply`** (`RAW_PLY_ROT_EULER_DEG`). Marble SPZ stores the INRIA y-DOWN frame and `world_labs_spz` NEGATES Y/Z, so its temp PLY is y-UP (+90 → Z-up; validated on a real Marble 1.1 interior 2026-08-10 — at −90 the furniture hung from the ceiling), while an unconverted vendor `.ply` keeps y-down and takes KIRI's own −90 convention. **Do not "unify" these two rotations** — the converter's negation is exactly the 180° between them.
- **Local import needs no backend**: `mixie.import_splat` (File > Import > Gaussian Splat, `moodboard/core/splat_import.py`) imports `.spz`/3DGS `.ply` through the same conversion/KIRI/orientation pipeline into `Splat_*` collections, with optional ground-at-origin.
- **Hide / select / delete go through the outliner, not a Mixar panel** (`moodboard/core/splat_lifecycle.py`, registered by `ui/splat_lifecycle_sync.py`). What the viewport shows is KIRI's GPU draw pass, not geometry, so a splat world's ONE handle is its proxy Empty — `finalize_splat_handles` (called by both importers) stamps `wl_role` (`splat`/`proxy`/`collider`) + the `mixar_splat_world` collection flag, sizes the proxy to ~4% of the world (KIRI's 0.1 is unclickable), draws it in front, and `_frame_objects` leaves it **active** (preferring MESH left nothing active at all — the mesh and collider are hidden by then). **Hiding** works because of the `MIXAR PATCH` in the vendored addon: `assets/vert.glsl` has always culled on the metadata texture's per-object visibility slot, but every upstream writer hardcoded it to `1.0`, so `mixar_object_visibility()` now feeds all four writers and a visibility signature next to `check_any_transforms_changed()` rebuilds the texture (a hide changes no transform). **Deleting** the proxy deletes the world: a depsgraph handler detects the change, a debounced timer prunes KIRI's process-global cache (its own pruner lives in a draw closure and leaves `gaussian_global_needs_update` set, which blanks *every* splat until KIRI's Update Scene), rebuilds the textures, and purges the leftovers — the hidden source mesh would otherwise keep rendering splat quads at F12. Purging is scoped to `mixar_splat_world` collections and `wl_role` objects only. Viewport visibility is mirrored onto the source mesh's `hide_render` for the same F12 reason. A proxy present but absent from the cache (undo, append) drops the cache so KIRI reconstructs from saved `gaussian_data`.
- **KIRI's render model**: the proxy draws splats via its own GPU shader pipeline during *interactive viewport redraws only*. F12/animation renders instead use the splat mesh's `KIRI_3DGS_Render_GN` camera-facing quads, which render **BLACK** until view/projection matrices are pushed into the modifier sockets — per-object `sna_dgs_object_properties.update_mode = 'Enable Camera Updates'` + `cam_update` (active camera). Director shot-render integration must enable that (or drive KIRI's Advanced Render flow); validated in-build — F12 EEVEE produces gaussian colour with camera updates on, black without.

## Unified Job Queue (`modules/common/job_queue/`)

All standard AI generation goes through **one** queue — do NOT create new `Job` subclasses for standard features.

- **Contract**: `POST /job-queue/jobs` (job_type, model, payload) submits; state is driven by the shared agent WebSocket (`job.update` pushes, `job.get`/`job.sync` reconciliation); `GET`/`DELETE /job-queue/jobs/{id}` for status/cancel (`common/api/services/job_queue_service.py`).
- **Entry point**: `enqueue_generation(kind="glb"|"image", feature_key, job_type, model, payload, label, ...)` in `core/enqueue.py`. Two generic jobs cover everything standard: `AsyncGLBJob` (submit→poll→download→import) and `SyncImageJob` (inline result→moodboard) in `core/generic_jobs.py`.
- **Per-feature enqueue helpers** build payloads and call `enqueue_generation()`: `moodboard/core/generation_enqueue.py`, `hunyuan/core/{retopology,uv,part,animate}_enqueue.py`. No literal model slugs in this layer — resolve via catalog (`catalog_default_model()`; `None` = abort submit, never substitute a slug) or `hunyuan/core/pro_model.resolve_pro_model_slug`.
- **Bespoke queues** (genuinely custom polling/result handling) keep their own files: `lookdev360_queue`, `scene_recon_queue`, `mesh_segment_queue`, `matgen_queue`, `world_labs_queue` (submit the catalog-backed `world_labs` job, download SPZ + optional GLB/panorama off the main thread, `world_labs_spz.spz_to_ply()`, then import the KIRI splat and collider).
- Lifecycle: PENDING → RUNNING_SUBMIT → RUNNING_POLL → RUNNING_DOWNLOAD → SUCCESS/FAILED (`core/queue_manager.py` + `queue_download.py`). Download policy in `core/downloader.py`: total deadline, Content-Length verification, bounded retry (never retry 4xx — presigned S3 URLs expire; never refresh URLs client-side).
- **Result latency contract**: pushes are at-most-once, so the sync watchdog IS the worst-case delay for a completed-but-unpushed job — `_SYNC_WATCHDOG_INTERVAL = 5.0` (was 30 s, which left finished image gens visibly frozen after the backend was done); do not slow it back down. Image results (`helpers.download_images_to_moodboard`) transfer ALL urls concurrently (pool capped at 4) into indexed slots so board order equals URL order regardless of completion race; partial failures drop just that slot. The main-thread `_apply` stays ONE batch — the undo push, `on_added` provenance hook and `on_done` all fire exactly once per job.
- Jobs constructed during synchronous agent script execution capture the explicit backend `agent_ctx` chat session/turn ids and Mixar instance id in top-level payload `agent_context`; older frames without `agent_ctx` fall back to the routing session/envelope request ids. User enqueues remain unstamped. Bespoke jobs that assemble payloads at submit time must forward the context captured by `Job` construction.
- Queue UI labels resolve through the generation catalog; keep raw identifiers only as offline/historical fallback. Never parse prompt text to derive labels; use `display_label` when `label` carries naming data. Job naming is shared across surfaces (Queue UIList, agent-bubble pill) via `core/labels.py:catalog_feature_label()` — empty on a catalog miss, never leak raw feature keys like `mesh_segment`. Composite workflows whose originating N-panel differs from the submitted service carry a catalog-resolved `origin_capability_key` — Scene Gen HP/LP and component-detail jobs stamp `CHARACTER_PARTS_CAPABILITY_KEY` (`moodboard/constants.py`) so their badge follows the Character Parts label.
- **Queue-activity feedback**: one toast under one stable id (`core/enqueue_toast.py`) tracks the queue from first enqueue to drain — STICKY while any job is active ("3 generations in progress" + View Queue, `QUEUE_ACTIVE_TOAST_TTL_MS = 0`), replaced on drain by a transient "N generations ready" summary, or dismissed when nothing succeeded (failures raise their own toasts). Counts derive from live queue snapshots on every `_notify()`, never a burst counter; the toast is re-pushed only when its rendered text changes; user dismissal (detected via `NotificationStore.contains()` — a sticky item's absence after a push can only mean the user closed it) is respected until the next `submit()`.
- **Queue-state redraw contract**: any surface showing queue state must be in `model_io.QUEUE_SURFACE_AREA_TYPES` — includes `AGENT_BUBBLE` (bubble and minimised pill live in their OWN wmWindows; tag their REGIONS, not just the area). The 0.5s repaint pump that advances the pill clock is `queue_status_icons`' blink timer, keyed on the ACTIVE set and started from `FeatureQueue._notify()` (not just the mirror listener, which would leave unlisted queues' clocks frozen).
- **`imported_object_names` must survive the post-import hook**: it is a job's ONLY handle on what it put in the scene, and every consumer resolves it through `bpy.data.objects.get()` — the "Mixar Generations" archiver (`asset_search/core/generation_library.py:_pick_mesh`) and the queue list's select-the-result click (`ui/queue_selection.py`). `AsyncGLBJob.on_imported` records the names the GLB carried and THEN runs the hook, and most hooks RENAME the import (Model Gen names the mesh after its source image, retopology appends `_low`) — which frees the name just recorded. So **a hook that renames returns its final name** and `on_imported` records that instead; inspect-only hooks (the rig stamper, the segment grouper — which renames MANY objects and has no single name to give back) return None and keep the imported names. A blank/None return is ignored rather than blanking the field. Getting this wrong is silent: the archiver logs `[GenLibrary] No mesh to archive` and every Model Gen result goes unarchived. Pinned by `tests/test_generation_library_archiving.py`.
- **"Mixar Generations" auto-archive**: completed image→3D generations are archived into a Mixar-owned asset library and embedded on queue drain (`asset_search/core/generation_library.py`, registered + auto-enrolled at startup). Membership is TWO filters that must agree — the watched feature queues (`_QUALIFYING_FEATURE_KEYS`: `image_to_3d_pro`, `model_3d`) and the per-job `GENERATION_LIBRARY_JOB_TYPES` (`image_to_3d`, `model_3d`). Both are needed: Scene Gen HP also submits `job_type="image_to_3d"` and is excluded ONLY by its queue not being watched, so widening the queue list silently starts archiving scene props. Hunyuan Rapid and future/unknown Model Gen services are deliberately out.

## Account Card & Usage (`modules/common/usage/`)

The top-bar profile dropdown is a **native card**, not a menu: greeting + email, plan chip, credit usage meter, a 2x2 grid of account actions, and a separated logout strip.

- **Surface split**: `MIXAR_PT_profile` (`space_mixie_chat/ui/topbar.py`) stays a plain Python popover and its `draw()` calls **`layout.mixar_profile_card()`**. Python keeps registration, poll and every operator the card invokes; C++ (`interface_mixar_profile_card{,_draw}.cc`) owns only pixels. Python keeps a `_draw_fallback_menu` behind `except AttributeError` so a build with older C++ never loses the account actions.
- **Elements are built through the ordinary `uiLayout` API, then tagged** with `UI_BUT2_MIXAR_CARD` (+ a `MixarCardElement` kind in `hardmin`, bar factor in `hardmax`) so Blender still computes sizes and the popover auto-fits — absolute placement inside a popover would lose that. Dispatch is claimed **before** the emboss/type chain in `ui_draw_but`, because card elements span several `ButType`s. `MixarCardElement::Count` is the sentinel `UI_mixar_card_element_get` range-checks against — **keep it last**, or a newly appended kind reads back as `None` and draws a blank row.
- **The card's element painters are a shared surface, not popover-private**: `layout.mixar_card_label(text, kind)` and `layout.mixar_card_button(kind, active_default)` (RNA over `UI_layout_mixar_card_tag_last`/`_style_last_button`, which live in `interface_mixar_section.cc` with the other mark-last helpers to keep the card files inside the size rule) let any Python-built layout tag items with card kinds — the AI Provider Settings dialog is the reference user. `mixar_card_button` also **sets or clears `UI_BUT_ACTIVE_DEFAULT`**: a props dialog containing an active-default button gets no automatic OK/Cancel row (`wm_block_dialog_create` guard; disabled buttons count, hidden don't), which is how a dialog owns its own footer. `MixarCardElement::DangerText` exists for inline error copy in such dialogs.
- **The layout sizes buttons from the default widget font; the card paints with its own scale and padding — the builder must measure that gap or labels are silently clipped.** `UI_fontstyle_draw` clips through `BLF_clipping` with **no ellipsis**, so an over-padded button just renders "Logout" as "Log" and "See Plans" as "See Plan" — no runtime signal at all. Two rules close it: button chrome (inset/pad/icon/gap) and the pill metrics live **once**, in `interface_mixar_card_paint.hh`, shared by painter and builder; and any row that collapses to its own estimate (`alignment_set` Left/Center) declares a measured width via `card_units_for_text()` + `mixar_card_button_chrome()`. The logout strip is therefore **full-width and centred by the painter**, never a centre-aligned row. The button painter also spends its padding down to a floor before letting glyphs clip, and the heading shrinks its point size to fit — belt and braces for translations and odd UI scales. Pinned by `tests/…::TestCardSizingContract`.
- **Button height comes from `scale_y_set()`, never `ui_units_y_set()`.** `ui_units_y` forces the enclosing *layout item's* height, but `ui_item_size()` still reports each button's own rect — created one unit tall and never told about its parent — so the row grows, the button stays ~20px and the extra height becomes dead space. Only `ui_item_scale()`, which `scale_y` drives, multiplies a child button's height. This is what the card's proportions rest on: `MX_R_MD` is a fixed 8px radius, so on a stock 20px button it lands at 0.4 of the height (and the roundbox clamp takes it to h/2), drawing every action as a **lozenge**; at `ROW_ACTION` (1.9) the same radius is about a quarter of the height and reads as the intended rounded rect. The card's vertical rhythm is gathered into the `ROW_*` constants at the top of `interface_mixar_profile_card.cc`, and `test_button_heights_use_scale_not_units` fails if `ui_units_y_set` comes back. `MIXAR_PT_profile.bl_ui_units_x` is **15**, not 17 — wider than that and the content sits in the left third with every label looking undersized for its surface.
- **One widget type, `UI_WTYPE_MIXAR_CARD`**, clearing both `wt.draw` and `wt.text`: every card element paints its own glyphs. The heading needs a size the generic text path can't give it, and a button needs its icon and label to travel as **one group** — the stock path pins the icon to the far-left slot and centres the label independently, opening a dead gap across the middle of a wide button.
- **The card draws its own thin-stroke glyph set** (`interface_mixar_card_icons.cc`: grid, sliders, document, alert, cross), built from the same rounded-box and AA-line primitives as everything else. Blender's stock `ICON_*` is weighted for toolbars and out-shouts the labels at card scale; `tests/…::TestCardGlyphs` fails if any `ICON_*` other than `ICON_NONE` reappears in the card. `MixarCardIcon` values are persisted in `hardmax`, so **append only**.
- **File layout**: `_card.cc` builds the layout, `_card_draw.cc` paints text/divider/quota bar, `_card_button.cc` paints the four button variants, `_card_paint.hh` holds the shared inline primitives, `_card_icons.cc` the glyphs. Split this way because the 500-line rule bites fast once a painter grows.
- **`uiBut::flag2` is a signed `char`** — upstream owns bits 0-1, Mixar 2-6, and `UI_BUT2_MIXAR_CARD` is bit 7, the **last one**. Always go through `UI_BUT2_MIXAR_CARD_SET`/`_TEST` (they round-trip through `uchar`) instead of relying on implementation-defined narrowing. If another bit is ever needed, widen the field rather than adding a second sign-bit special case.
- **Palette lives in `interface_mixar_palette.hh`** (`MX_*` tokens), shared by every `widget_mixar_*` function and the card — previously duplicated inline in `interface_widgets.cc`. Never re-hardcode the hexes.
- **No backend work**: `GET /api/v1/subscriptions/status` (`common/api/services/subscription_service.py`, `APIModule.SUBSCRIPTIONS`) already returns what the web dashboard's usage bar uses. **It answers 404 for free-tier accounts** — a normal state, not an error, so calls pass `raise_for_status=False` and the 404 branch produces `snapshot_free_tier()`. `/auth/me` supplies `name` (optional) for the greeting.
- **`usage_pct` is the backend's, never recomputed client-side** — the server owns grandfathered per-cycle and trial allocations plus clamping. The card shows the *complement* (percentage **remaining**) and the bar **depletes**, unlike the dashboard's "% used" fill.
- **RNA is the only channel to the card**: C++ can't read a Python module cache, so `core/poller._mirror_to_rna` projects the snapshot onto **WindowManager** properties (`mixar_usage_*`, `mixar_account_name`). WindowManager, never Scene — a plan and credit balance must not be serialized into a shared `.blend`. `tests/test_usage_meter.py::TestCardRnaContract` pins both directions of the name list, since a typo in C++ reads as a missing property and silently draws zeros.
- **State/poller split**: `core/state.py` is pure Python (no `bpy`) so percentage/threshold/format logic is unit-testable; `core/poller.py` owns refresh timing. Draw callbacks **only read** — a popover can redraw on every mouse move.
- **Refresh triggers**: a 5s supervising tick against a 60s TTL, plus a forced refresh on **queue drain** (`job_queue/core/enqueue_toast.py:_push_summary` — generations are what spend credits), behind a 10s rate floor. Logout clears cache + RNA + greeting immediately (`auth_ops._clear_account_name`); login repopulates via `core/account.apply_from_user_info`. Fetch runs on a daemon thread, write-back through a one-shot timer.
- **Thresholds are duplicated across languages and must agree**: `constants.USAGE_CRITICAL_PCT`/`USAGE_WARNING_PCT` (20/50 % remaining) vs `CARD_USAGE_CRITICAL_FACTOR`/`CARD_USAGE_WARNING_FACTOR` in `interface_mixar_profile_card_draw.cc`. Pinned by `test_thresholds_match_the_cpp_card`.
- **The quota bar keeps its percentage in a reserved slot to the right, never inside the fill** — text on the fill has to switch colour with how far the fill reaches, which makes the card's most important number least readable exactly at the extremes. (Re-confirmed 2026-08-19 against a design showing it inside the fill; the design was not adopted on this point.) Healthy uses the teal→cyan ramp; warning/critical are flat (a two-tone alarm reads as a gradient artifact). A non-zero remainder never rounds below one bar-height of colour.
- **`uchar[4]` colour literals must state alpha explicitly.** A three-value initializer zero-fills alpha and the shape draws completely invisible — this is exactly how the bar's fill silently disappeared once. `tests/test_usage_meter.py::TestCardColourLiterals` scans the palette and card sources for it.
- **A credit balance above the cycle allocation is real** (topped-up credits and shared team pools carry over). The meter reads **100%** there — the backend clamps `usage_pct` to 0, which is the correct reading (none of the allowance is spent), so the bar is full rather than over-full. Do not "fix" the ratio by hiding the denominator. The raw pair ("424,285 of 5,500 left") is currently **not drawn**: `CARD_SHOW_CREDIT_FIGURES = false` in `interface_mixar_profile_card.cc` — the percentage carries the meaning and the pair read as noise beside it. Kept as a flag rather than deleted, since the formatting and the above-allocation branch stay correct for whenever it returns. **The stale notice shares that slot and is deliberately NOT gated by the flag** — it is the card's only signal that the figures above it are old.
- **Failure/edge states are explicit, never a misleading number**: before the first fetch the card says "Checking usage…" rather than drawing an empty bar; a failed fetch keeps the last good figures and labels them "couldn't refresh"; free accounts get no bar (no allocation to meter) and a "See Plans" CTA. "Buy Credits" only appears when `can_top_up` (subscribed, not trial, not cancelling — mirrors the server rule behind `/subscriptions/credit-topup`). Purchase flows stay on the web dashboard via `mixar.open_billing` → `create_dashboard_handoff_url`; the client never renders payment UI.

## Generation Catalog & Dynamic Params

- `bootstrap/generation_catalog_cache.py` + `bootstrap/generation_catalog/{storage,queries}.py` — ETag-revalidated cache of `GET /api/v1/generation-catalog` (capabilities → services → models → param schemas, styles, credit costs); persisted to disk so panels render instantly; cleared on logout.
- `modules/common/generation_params/` — builds one PropertyGroup per (service, model) from schemas, attached to **WindowManager** (safe re-registration, no .blend persistence). `draw_service_params()` renders; `collect_params()` returns the payload dict; `core/assemblers.py` puts params in `payload["params"]` (snake_case). **Never hardcode param names** — the backend adapters own all vendor mapping; never build provider shapes client-side.
- Every catalog-driven tab keeps its legacy hardcoded UI as the offline/pre-auth fallback — **except** catalog-only capabilities (AI Render, Auto Rig, Video Gen), which stay hidden until the backend publishes an enabled service/model and have no hardcoded submit fallback. Generate operator `bl_idname`s and `scene.hunyuan.*` prop groups are **frozen agent contracts** — don't rename.

## Agent System (backend-driven)

Backend runs a LangGraph orchestrator with 200+ tools. Tool execution: LLM → backend validates → Blender script over WebSocket → script reads `__PARAMS__`, emits `print("__RESULT__" + json.dumps(...))` → result returns to LLM. Client-side execution runs through `space_mixie_chat/core/main_thread_executor.py` / `core/executor.py`.

The safe executor exposes `hashlib` and `struct` for local content digests and deterministic binary packing in first-party transaction scripts. Filesystem, process, and unrestricted network modules remain blocked.

## Key Patterns & Gotchas

- **Parallel bpy work in progress**: `docs/parallel-bpy-plan.md` and
  `docs/parallel-bpy-touchpoints.md` define the runtime migration and safety gates.
  `src/source/blender/blenlib/BLI_mixar_task_access.hh` provides native read/write
  leases and lifecycle barriers, now joined to ID lifetime pins through
  `BLI_mixar_native_access.hh`; RNA and script-executor integration is unfinished. The existing
  executor remains serial, and arbitrary background-thread bpy calls remain
  unsupported. Native lease overlap is not evidence of parallel bpy execution.
  The `parallel-python` build variant uses its own generated source/cache/app
  and a probed free-threaded Python ABI; its startup patch keeps the GIL enabled
  during migration. Build details and current omitted dependency coverage are
  in `docs/parallel-bpy-build.md`. `overlay.sh` also applies the reserved
  `src/source/blender/mixar_patches/*.patch` directory in filename order with
  zero fuzz; patch context drift fails the build. RNA wrapper invalidation now
  uses `python/generic/py_capi_weakref.hh`: synchronized owned callback state,
  detached batches, strong Python referents and no decrefs under the metadata
  mutex. The registry is integrated through patch `0003`; its no-GIL native
  stress tests do not establish native ID pinning or concurrent RNA access.
  `BLI_mixar_lifetime_access.hh` and `BKE_mixar_task_lifetime_domain()` now gate
  bounded native task pins against participating kernel destruction boundaries
  (patch `0004`); pins must never span Python callbacks or main-thread waits.
  Patch `0005` enables only an experimental-build C++ retirement diagnostic,
  not a parallel-script API. See `docs/parallel-bpy-native-retirement.md` for
  coverage, the self-pinning protocol invariant and outstanding native callers.
  Patch `0006` and `python/intern/bpy_task_context.cc` add experimental owned
  task contexts, thread-local call depth/write permission, facade routing and
  scene-owner invalidation. Ten interleaved Python workers pass context isolation
  with the GIL still on; context methods and cached `temp_override` entry are
  gated. This is not complete script admission or a read-only sandbox. See
  `docs/parallel-bpy-task-context.md` for ownership and validation limits.
  `BLI_mixar_native_access.hh` now joins read/write leases with lifetime pins and
  opaque, non-reused native handles. Patch `0007` revokes handles at protected ID
  teardown entries. `BKE_mixar_task_mesh_translate` uses this layer for a bounded
  native mesh write; patch `0008` exposes a background-only diagnostic, not a
  concurrent bpy API. See `docs/parallel-bpy-native-handles.md` for contracts.
  Patches `0009`/`0010` add internal owned-buffer mesh transfers and route the
  exact prepared collection's real `foreach_get/set('co', ...)` methods inside
  an experimental worker scope. Python conversion occurs before native admission;
  leases/pins end before Python reattachment. No arbitrary script admission is
  enabled. See `docs/parallel-bpy-python-transfers.md` for the current type limits
  and fixed-program background diagnostic. Patch `0011` adds a strict isolated
  diagnostic startup mode with matching GIL-on/GIL-off conditions; it skips
  startup scripts/add-ons and admits only the fixed audited transfer program.
  Normal startup remains GIL-on. See `docs/parallel-bpy-isolated-python.md` for
  invocation, ownership boundaries and validation status; this is not a general
  switch for concurrent scripts.
  Native conflict waiting now uses coordinator change tokens and condition
  variables; scoped transfers can retry pre-mutation conflicts after releasing
  every lease/pin. Deadlines and cooperative cancellation bound the wait. This
  protects individual calls, not multi-call read/modify/write transactions.
  See `docs/parallel-bpy-conflict-wait.md` for semantics and validation status.
  Patch `0012` admits scoped Mesh name/vertices lookup, collection length/truth
  and worker-side binding of real foreach methods. Native metadata is copied
  under read ownership before Python allocation; roots/collections remain real
  retained bpy wrappers. Unsupported attribute reads and mesh/collection/RNA-class
  assignments are gated. This is not general RNA admission or a sandbox; see
  `docs/parallel-bpy-rna-lookup.md` for the remaining discovery/callback boundaries.
  Patch `0013` and `bpy_task_main_dispatch.cc` add a bounded queue for audited
  main-thread RNA fallback. Workers own arguments and detach without pins while
  waiting; Main drains cooperative native access before each action. Queued
  deadlines/cancellation can withdraw work, but an action already running returns
  its actual result without replay. The real `mesh.vertices.add` lookup/call is
  the first integrated path, validated alongside GIL-free worker computation and
  transfers. This isolated request pump is not GUI scheduling or general script
  admission. See `docs/parallel-bpy-main-dispatch.md` for evidence and boundaries.
  Patch `0014` adds a scoped `Mesh.from_pydata` bridge for worker-authored
  surfaces. It snapshots bounded exact geometry inputs and dispatches the whole
  legacy Python method on Main, checking empty state at execution. The hook is
  resolved at call time because `_bpy_types` loads before native method
  registration. Existing native coordinate transfers remain parallel; this is
  not general Python-method admission. See `docs/parallel-bpy-topology.md` for
  validation status and remaining script/UI requirements.
  Patch `0015` extracts `bpy_task_script.cc` from the diagnostic: trusted native
  callers supply bounded sources, filenames and validated roots; Main compiles
  every script before launch, and each worker owns its globals/builtins and
  result/error traceback. The per-task print callable uses `bpy_task_output.cc`
  with a bounded native sink and rejects writes after task completion. It does
  not redirect global stdout or capture arbitrary module I/O. The real-app
  diagnostic now runs ten distinct sources through this runner. No user-facing
  source admission is enabled; see `docs/parallel-bpy-script-runner.md`.
  Patch `0016` connects the runner to fresh per-script native contexts.
  Context facade reads precede the mesh gate and return owned values prepared
  on Main; selection reads return new lists and scene handle/epoch metadata
  rejects expired owners. The runner enters/exits each context around its mesh
  scope, preserving script exceptions during cleanup. GIL-free app tests cover
  scene/active-object/selection reads, cached override rejection and unchanged
  Main context address/selection. These are assigned snapshots, not a live UI
  context or general operator support; see `docs/parallel-bpy-runner-context.md`.
  Patch `0017` carries assigned scene/active-object/selection snapshots through
  audited Main callbacks. The context bridge owns request captures and constructs
  a fresh Main-only context under the dispatch drain barrier. It attaches Main's
  window manager/message bus (required by RNA updates even in background mode),
  keeps window/area/region unset, enables writes only there and restores Main
  state after Python/native errors. Worker contexts
  are never reused across threads. Existing mesh fallback calls use this bridge;
  live UI contexts and general operator admission remain pending. See
  `docs/parallel-bpy-dispatch-context.md`.
  Patch `0018` adds assigned Object roots to script preflight and worker scope.
  Object identity dispatch precedes the Mesh gate: `data`/`name` reads and whole
  `location`/`rotation_euler`/`scale` assignments use Main's context-aware RNA
  fallback. Main validates live Object/Mesh identity; workers snapshot three
  exact finite coordinates before dispatch. Mutable mathutils getters/component
  edits remain gated. Experimental RNA initialization also imports mathutils on
  Main to ready its native types before RNA values can reference them, including
  when startup scripts are skipped. This does not admit worker mathutils calls.
  See `docs/parallel-bpy-object-access.md`.
  Patch `0019` adds owned mathutils Vector views for assigned Object location
  and scale. Callbacks resolve a unique per-script type token, then marshal reads
  and value-conditional component/whole-vector writes through Main. Stale writes
  fail before mutation; component writes preserve other live components. Escaped
  and later-scope views reject access, including an early mathutils ownership
  check before local buffer writes. See `docs/parallel-bpy-vector-views.md`.
  Patch `0020` extends owned views to assigned Object Euler rotations in the six
  Euler modes, with angle/order conflict checks and normal Main RNA publication.
  It propagates Euler callback errors, bounds partial-slice writes correctly,
  and handles empty input in the common numeric parser. Task-owned Vector/Euler
  buffers cannot be exported past scope checks; ordinary copies retain buffers.
  Quaternion/axis-angle modes, RNA-backed matrices and unrestricted mathutils remain outside
  admission; see `docs/parallel-bpy-euler-views.md`.
  Patch `0021` routes the retained assigned `Mesh.transform` callable to a native
  mesh write lease after owned matrix argument conversion. Vertex transforms run
  on the script's calling thread; Blender's custom-normal helper preserves normal
  behavior and implicit-sharing ownership. Position caches become dirty before
  later normal work can fail; Main retains post-join depsgraph publication. This does not admit viewport/undo or arbitrary Matrix callbacks;
  see `docs/parallel-bpy-mesh-transform.md`.
  Patch `0022` assigns matrices allocated during a script to a retained per-script
  token and thread-local scope. Matrix and row/column/translation access remains
  scope-checked, raw buffers are refused, and local freeze/resize behavior keeps
  ownership intact. `Mesh.transform` can snapshot exact live owned 4x4 Matrix
  values without invoking unclassified RNA callbacks. Live worker exchange tests
  reject foreign Matrix reads/writes/transforms before storage access in both GIL
  modes. This remains an internal controlled runner, not public arbitrary-source
  admission. See `docs/parallel-bpy-local-matrices.md`.
  Patch `0023` adds worker-local Python execution checkpoints for cancellation
  and deadlines, with a retained stop outcome even when caught and normal finally
  cleanup. Tracing is restored before task-scope teardown; native calls still need
  their own boundaries. This is cooperative cancellation and does not admit
  arbitrary source or promise a hard timeout. Validation is recorded in
  `docs/parallel-bpy-execution-checks.md`.
  Patch `0024` prepares up to 64 declared roots per script, validates Mesh/
  vertices/handle agreement on Main, and routes each admitted operation by
  retained wrapper identity across the worker's root set. Object view tokens
  remain per root; scope teardown is explicitly LIFO. Dynamic ID registration
  and public source admission remain open. Validation is recorded in
  `docs/parallel-bpy-multiple-roots.md`.
  Patch `0025` separates worker RNA admission from Mesh-root membership and
  cancellation tracing. Scene-only tasks keep the gate active through context
  teardown; common legacy validity checks and pointer/protocol/iterator entry
  points reject unaudited worker access. An absent primary root requires a Scene;
  additional roots remain explicit. Public source and dynamic ID creation stay
  unavailable; see `docs/parallel-bpy-scene-only.md`.
  Patch `0026` adds opt-in worker Mesh/Object creation through Main registration,
  canonical data/link callables, worker-only dynamic root adoption and a retained
  per-task created-ID ledger with post-join dependency publication. Mathutils
  view callbacks are registered before workers launch. GIL-on/off app, failure,
  capacity, independent save/reopen and inspected render checks pass; public
  arbitrary scripts and live GUI/undo remain unavailable. See
  `docs/parallel-bpy-creation.md`.
  Patch `0027` adds a bounded native change journal and runner-owned publication
  for admitted existing Mesh/Object/Scene changes. Native leaves record before
  mutation; mutating Main callbacks capture the originating journal without
  worker TLS. Outcomes expose affected IDs and publication failures, including
  partial script errors. GIL-on/off evaluated-geometry controls, native journal
  sanitizers and persistence/render regressions pass; see
  `docs/parallel-bpy-change-publication.md`.
  Patch `0028` routes admitted cube/plane primitive operators to Main before
  the Python wrapper reads live context. It preserves Main selection, captures
  newly allocated native IDs, adopts the completed Object/Mesh root and refreshes
  only the worker's owned active/selected context. Direct worker native operator
  call/poll/introspection entries are guarded. GIL-on/off, failure/capacity,
  serial-reference and independent save/reopen/render checks pass; see
  `docs/parallel-bpy-operators.md`.
  Patch `0029` adds isolated external source batches: strict CLI manifest input,
  Main-only source admission, restricted worker builtins and read-only module
  facades, then the existing native runner and shared-scene save. Normal startup
  stays GIL-enabled. External GIL-on/off overlap, error/deadline, readonly
  capability and independent save/reopen/render checks pass. Admission constants
  live in the chat module constants.py. This is cooperative source/API admission,
  not hostile-code sandboxing or completed live GUI concurrency. See
  `docs/parallel-bpy-source-admission.md`.
  External source manifests also accept an existing blend file and declared
  Object aliases. Main loads with embedded scripts disabled before preparing
  capabilities or roots; the native bridge then uses the established root/epoch
  preflight and conflict leases. Selection, untouched IDs and partial results
  stay explicit. External GIL-on/off shared-Mesh accumulation, invalid declarations,
  partial existing/new edits, input-hash preservation, embedded-script suppression
  and independent reopen/render checks pass; see `docs/parallel-bpy-existing-scene.md`.
  Patch `0030` adds one-batch admission and scoped exclusion of unrelated RNA
  calls at covered native entries. A batch refuses existing legacy intervals;
  new legacy intervals are rejected until runner cleanup completes. The native
  metadata gate never waits on Python or owns data. GIL-on/off probes reject
  a batch during a real paused RNA setter, nested batches, and 15 unrelated
  cached/direct accesses during execution; 14 app checks and metadata sanitizer
  checks pass. Uncovered native modules and GUI/job lifecycle remain unfinished.
  See `docs/parallel-bpy-batch-exclusion.md`.
  Patch `0031` extends that scoped exclusion over eight native BMesh/BVH/GPU
  callers that retain RNA pointers, and over the full `pyrna_struct_as_ptr`
  function. The shared admission macro is a no-op outside the experimental ABI.
  The paused BMesh import and 23 unrelated-access rejection probes pass in both
  GIL modes; all 14 app checks pass. Live GPU drawing, escaped BMesh lifetimes and
  broader native/GUI admission remain unfinished. See `docs/parallel-bpy-native-callers.md`.
  Patch `0032` adds Main host ownership around the entire isolated source
  controller, from validation and scene preparation through batch cleanup,
  receipt conversion and save. A native callable wrapper owns RAII release;
  the source bridge requires an idle host. Sequential batches are allowed,
  nested hosts/batches are rejected. GIL-on/off probes preserve exclusion across
  two batches and release it after a Python exception; 14 regression app checks,
  one startup-boundary check and metadata sanitizers pass. General GUI/native-job
  admission remains unfinished. See `docs/parallel-bpy-host-session.md`.
  Patch `0033` adds task-owned indexed Mesh vertices, iteration and coordinate
  Vectors. Native leaves resolve logical indices under Mesh leases; component
  and whole-vector writes compare their read snapshot, while direct co assignment
  is one write. Per-root tokens prevent foreign/expired access and mutable input
  sequences are copied before conversion. Immutable tokens and owned iterators
  reject foreign/expired access. Seventeen app checks pass, including forced
  comparison conflicts, input-list mutation, shared increments and independent
  reopen/render proof. Exception formatting cannot prevent partial-scene save
  when arguments retain expired views. Broader native/GUI support is unfinished;
  see `docs/parallel-bpy-vertex-access.md`.

  Patch `0034` adds Main-owned memfile checkpoints around external source
  batches after preflight and after join/publication. A single undo restores
  the entire batch baseline; redo restores retained partial failures without
  script replay. The native receipt exposes checkpoint errors separately, and
  the controller saves before reporting them. History retains at least the
  newest checkpoint pair. This is isolated-background lifecycle support;
  interactive undo and GUI admission remain unfinished. Memfile decode now
  drains task pins and invalidates every handle/scene epoch, including IDs
  restored in place. All 17 app checks, 54 native/patch checks and registry
  sanitizer runs pass (2026-09-10); the repository suite has 1,659 passes and
  the two unchanged SSO/feedback-size failures;
  see `docs/parallel-bpy-undo.md`.

  Patch `0035` preserves batch receipts after thread-creation failure. Main
  joins started workers, publishes their retained edits and records undo before
  returning a separate launch error. Rows distinguish launched/evaluation-started
  tasks from `not_started` records with null thread IDs. The shared persistence
  helper saves before reporting launch failure, without retrying scripts. Native
  fault probes cover failure after zero, one and three launches. All 17 app
  checks and six independent failure-scene reopen cases pass (2026-09-10);
  the repository has 1,660 passes and two unchanged failures. See
  `docs/parallel-bpy-launch-recovery.md`.

  Patch `0036` admits owned `Mesh.copy()` / `Object.copy()` methods. Immutable
  root tokens reject foreign/expired cached methods; Main performs native ID
  copying, records the ID before wrapping, and returns a new root for worker
  adoption. Object copies share Mesh data; Mesh copies get independent writable
  storage through Blender's existing copy-on-write leaves. New copies clear the
  inherited selected bit so linking preserves Main selection. Each copy uses
  one creation-budget slot; local Object-mode data without shape keys only.
  All 20 app checks pass (2026-09-10), including 21-object/11-mesh save/reopen,
  coherent copies during shared translations and inspected render. Repository:
  1,662 passes and the unchanged feedback-size failure. See
  `docs/parallel-bpy-id-copy.md`.

  Main dispatch now has a nonblocking `poll()` that retains its drain barrier
  between calls; the background `pump()` remains a blocking adapter. Native
  probes cover polling during a held Mesh lease, cancellation and close. The
  normal GIL-on experimental GUI has a repeatable QA scenario: open a saved
  ten-worker scene, inspect all meshes, edit through native keys, undo/redo and
  save/reopen with inspected viewport captures. This is a serial GUI control,
  not live GUI parallelism. Classified Main/native jobs, live viewport ownership and normal
  GIL-off startup remain unfinished.
  See `docs/parallel-bpy-interactive.md` for the ordered integration touchpoints.

  Patch `0037` moves worker lifetime into Main-owned `BPYTaskScriptSession`
  storage with start/poll/cancel/finish and a blocking compatibility adapter.
  Needed Python inputs, roots and execution metadata survive the caller's
  source vector. Finish publishes/records undo once, caches its outcome and
  releases admission; a retained completed session permits another batch.
  Early destruction is an emergency blocking cancel/drain/finalize fallback.
  Native callback data and optional external cancellation flags remain borrowed
  through finish. This internal session does not enable GUI admission or
  classify ordinary Main/native actors. See `docs/parallel-bpy-script-sessions.md`.
  All 20 background app checks and the normal GIL-on GUI regression pass
  (2026-09-10); repository: 1,663 passes and the unchanged renderer-size failure.

  Patch `0038` adds a Main-owned asynchronous source host registry and Python
  `SourceBatch` controller. Exact integer handles retain one batch across
  start/poll/cancel/finish; premature close, stale handles and foreign threads
  are rejected. Controller finish persists once and releases the host; context
  exit cancels/drains partial work and preserves the original Main exception.
  `WM_exit_ex` drains abandoned hosts before handler/undo/Main teardown, without
  automatic scene persistence. There is no Python finalizer that could release
  native ownership from a worker. Normal GUI admission remains closed; Main
  actor classification and native job/draw integration are still required.
  See `docs/parallel-bpy-source-host.md`. The 20 background app checks and GUI
  regression pass in both required startup contexts; eight new host scene
  outputs reopen correctly. Repository: 1,664 passes, 21 optional skips and the
  unchanged feedback-renderer size failure (2026-09-10).

  Classified Main access now closes the blanket Python/native Main bypass
  during active batches. Private `BPYTaskMainAccessScope` grants exist only in
  quiescent session preparation/finalization or a dispatcher action holding its
  drained native barrier. No grant survives launch, polling or action failure.
  Unrelated Main RNA/cached-view/operator and guarded BMesh/BVH/GPU entries fail
  between polls, including after workers are ready but before finish. Foreign
  exclusion is unchanged. Patch `0039` registers the isolated grant unit; its
  transport probe compiles that actual implementation. Native UI/job/draw actors
  that bypass Python remain unclassified, so GUI admission stays closed.
  Unclassified Main call intervals also prevent reentrant host/batch admission
  from conversion callbacks; workers cannot outlive the suspended native frame.
  See `docs/parallel-bpy-main-access.md`. Final checks: 20 background app tests,
  the normal GUI scenario, and 1,665 repository passes with one unchanged size
  failure. Transport/grant ASan+UBSan and TSan checks pass; full-app and legacy
  RNA admission are not covered by those sanitizer runs (2026-09-10).

  Patch `0040` moves host/batch admission into the shared kernel singleton
  `BKE_mixar_task_admission` and reserves every experimental-ABI WM job from
  creation through final free. Pending/running/restarting jobs block new script
  admission; jobs registered under an existing host remain suspended until it
  closes, including persistence after batch finish. Reservations span init,
  worker, update/end/completion and custom-data free callbacks, with no gap on
  restart. Main setup/free under a live host, borrowed pending-data lifetimes
  and jobs outside `WM_jobs_get` still need native actor ownership; GUI source
  admission remains closed. See `docs/parallel-bpy-native-jobs.md`.

  Patch `0041` extends native admission to sequencer prefetch, which bypasses WM
  jobs. `BKE_MixarTaskJobScope` atomically admits immediate work before scene
  access. The prefetch entry owns a temporary reservation and its retained job
  owns one through stop, restart, worker join and evaluated-data destruction.
  Restart joins the old thread before rebuilding its evaluated scene. A stopped
  retained job deliberately still blocks hosts; future interactive scheduling
  must free it at an owned Main boundary. Normal GUI admission remains closed.
  See `docs/parallel-bpy-prefetch.md` for exact lifetimes and remaining scope.

  Patch `0042` adds `BPYTaskMainFrame`: nonblocking drain of registered native
  script leaves, retained ownership between polls, and a private Main RNA grant
  only during the bounded callback. Nested frames/close cannot steal ownership;
  errors release it. Host/batch and source-controller entry reject pending or
  running frames; native session wait/finish reject them too. Queued lifecycle/quit transitions must avoid waiting under
  this barrier; patch `0045` supplies the native window-loop bridge. See `docs/parallel-bpy-main-frames.md`.

  Patch `0043` adds `BPYTaskScriptScheduler`, owning a session and Main frame
  beneath a caller-owned host. Cancellation from a frame queues intent; the
  next tick drops frame ownership before servicing cancellation. Completion
  finalizes once outside frames and caches the outcome. Emergency destruction
  releases a pending frame before session drain/join. The background source
  controller retains explicit finish semantics; patch `0045` adds the native
  WM bridge, while deferred file/undo/window transitions remain open. See
  `docs/parallel-bpy-scheduler.md`.
  The supported build, six native scheduler cases in both GIL modes, all 20
  background app checks and inspected GUI regression pass (2026-09-10).
  Repository: 1,669 passes, 21 skips and the unchanged feedback-renderer size
  failure. Scheduler/session sanitizer coverage is not claimed.

  Patch `0044` adds `BPYTaskLifecycle`, retaining the host from binding
  preparation through result persistence. Main-only exit interception stores
  only the first exit code, including zero; subsequent ticks drive control-only
  cancellation. Close rejects live/reentrant/frame use and releases scheduler
  before host; take_exit requires close and consumes the code once. WM_exit
  retains its noreturn contract. UI callers use the returning WM_exit_request,
  and wm_exit_schedule_delayed captures requests before reading window state.
  Patch `0045` supplies the native window-loop drive below. The background
  SourceBatch contract is unchanged. See `docs/parallel-bpy-lifecycle.md`.
  Build, six native lifecycle cases in both GIL modes, all 20 background app
  checks and inspected GUI QA pass (2026-09-10). Repository: 1,669 passes,
  21 skips, unchanged renderer-size and SSO reply-list timing failures; the
  focused SSO rerun passes. Full-app/lifecycle sanitizer coverage is not claimed.

  Patch `0045` transfers a started lifecycle to `BPY_task_window_loop_submit`.
  WM_main drives bounded steps; initial refresh/events/handlers/notifiers/draw
  run inside drained frames. Python attaches before control but context refresh
  and clear stay inside owned scene phases. Completion runs once under host and
  lifecycle reentrancy guards; Python captures die before host release, native
  keepalive data after it, with admission blocked through all cleanup. Successful
  persistence returns the first quit code only after close; WM_main replays it
  before another event. Completion failure suppresses quit without retrying.
  Emergency WM_exit_ex cleanup drops its own pending frame before cancellation
  and drain. Source submission remains native-only; GUI admission, file/undo/
  window transitions, normal no-GIL startup and broader bpy support remain open.
  See `docs/parallel-bpy-window-loop.md` for touchpoints and acceptance cases.
  Build, nine native window-loop cases in both GIL modes, all 20 background
  app checks and inspected GUI regression pass (2026-09-10). Repository: 1,671
  passes, 21 skips and the unchanged renderer-size failure. Live GUI parallel
  admission and full-app/window-loop sanitizer coverage are not claimed.

  Patch `0046` extends lifecycle capture to native function-pointer continuations
  with no borrowed window/context/Python payload. First pending action wins
  across raw exits and continuations. The window bridge yields the continuation
  only after successful completion and full cleanup; WM_main invokes it before
  another event. Whole quit defers before save-dialog creation or Agent Bubble
  teardown, then resolves a fresh dialog host and resumes existing save choices.
  Already-confirmed quit callbacks defer separately, preserving that choice.
  File/undo/individual-window transitions and live source admission remain open;
  a low-level deferred window close alone would break removal loops. See
  `docs/parallel-bpy-quit-continuations.md` for the exact boundary and limits.
  Build, fifteen native continuation/ownership cases in both GIL modes, all
  20 background app checks and inspected GUI regression pass (2026-09-10).
  Repository: 1,672 passes, 21 skips and the unchanged renderer-size failure.
  A live parallel save-dialog scenario and full-app sanitizer coverage remain
  unproven; normal GUI source admission remains closed.

  Patch `0047` adds owned native action payloads to the lifecycle and window
  bridge. Directional Undo/Redo stores only direction/refresh, WM session UID
  and scene epoch; the normal operator queues before clearing history, and
  replay validates the current global memfile target after finalization/close.
  Stale or missing targets reject; completion failure discards the request.
  A native transition reservation blocks scripts, foreign legacy calls and new
  native job starts through undo callbacks/cleanup. A one-use direction ticket
  rejects nested undo; jobs queued by pre-handlers are freed before decode.
  Native synchronous/history/repeat/gizmo/benchmark callers reject unsafe
  transitions instead of proceeding after a pretend asynchronous undo. Owned
  history/file/window targets, user-edit checkpoint policy and live admission
  remain open. See `docs/parallel-bpy-deferred-undo.md` for scope and evidence.

  Validation: supported build and all 20 app checks pass, including seven
  owned-undo cases in both GIL modes and fifteen window-loop cases per layout.
  Normal GUI edit/undo/redo/save/reopen passes with all three captures inspected
  and the owned process exited. Standalone admission ASan/UBSan and TSan pass;
  full-app/undo sanitizer coverage is not claimed. Repository: 1,673 passes,
  21 skips and the unchanged 539-line renderer-size failure. Evidence is in
  `build/parallel-python-evidence/owned-undo-20260910/manifest.json`.

  Patch `0048` makes global undo checkpoints chronological during an owned
  batch: Main user checkpoints may capture already-applied worker edits, and
  finalization records changes since the latest live memfile checkpoint. The
  owner retains scene epoch/WM UID rather than an UndoStep that history limits
  can free. Checkpoint/group entries require Main access and reject transition
  callbacks. Mode-specific/modal policies and live admission remain open; see
  `docs/parallel-bpy-chronological-undo.md` for semantics and validation.

  Validation: all 20 app checks pass, including nine deferred-undo cases in
  both GIL modes and both new chronological checkpoints. Original history
  pruning and object/mesh undo-redo states are checked in the real app.
  Normal GUI QA passes with three inspected captures and owned process exit.
  Repository: 1,674 passes, 21 skips and the unchanged renderer-size failure.
  The test rendezvous now releases Python briefly while waiting; production
  deadlines are unchanged. Initial failed runs are retained. Evidence:
  `build/parallel-python-evidence/chronological-undo-20260910/manifest.json`.

  Patch `0049` publishes new worker change-journal revisions inside each
  exclusively drained Main frame, before its callback. Per-task Main cursors
  advance only after successful dependency-graph tagging; cumulative final
  attribution is retained. Invalid/overflowed publication enters the existing
  scheduler cancellation/drain path. The fixed app diagnostic checks evaluated
  geometry and transforms between two live worker phases plus failed-journal
  cleanup. GUI source admission remains closed; see
  `docs/parallel-bpy-frame-publication.md` for scope and validation.

  Validation: supported build and all 20 app checks pass, including evaluated
  geometry/world transforms while workers remain alive in both mesh layouts
  and both GIL modes. Failed journal publication drains and reaches completion
  with attributed errors. Native journal ASan/UBSan and TSan pass; full-app
  instrumentation is not claimed. Normal GUI QA passes with all three captures
  inspected and owned PID absent. Repository: 1,675 passes, 21 skips and the
  unchanged renderer-size failure. Evidence (including initial failures):
  `build/parallel-python-evidence/frame-publication-20260910/manifest.json`.

  Created-ID records now store session IDs checked against the scene epoch,
  rather than retaining native pointers for later publication. Every frame
  validates existing records and tags new IDs; final receipts separate live
  `created_ids` from `removed_created_ids`. Deletion causes cancellation/drain
  and does not transfer ownership to same-name replacements. All 20 app checks
  pass, including nine frame cases in both GIL modes; three deletion paths
  report two removed IDs and eighteen live IDs without changing replacements.
  Normal GUI QA passes with inspected captures and owned PID absent.
  Repository: 1,675 passes, 21 skips and the unchanged renderer-size
  failure. See `docs/parallel-bpy-created-id-lifetimes.md` and
  `build/parallel-python-evidence/created-id-lifetimes-20260910/manifest.json`.

  Patch `0050` queues native start requests for the outer window-loop boundary,
  after the originating Main RNA continuation returns. Requests own native
  values and a captured scene epoch; duplicate/nested starts are rejected,
  shutdown discards unstarted work, and failure after submission still drains
  the worker lifecycle. All 20 app checks pass, including eight start cases
  in both GIL modes; normal GUI QA passes with three inspected captures and
  owned process exit. Repository: 1,676 passes, 21 skips and the unchanged
  renderer-size failure. GUI source admission remains closed. See
  `docs/parallel-bpy-window-start.md` and
  `build/parallel-python-evidence/window-start-20260910/manifest.json`.

  Patch `0051` adds opt-in normal GUI no-GIL runtime validation through
  `MIXAR_PARALLEL_GUI_NO_GIL=1` (default off, ignored by explicit background
  diagnostic modes). Unmanaged foreign RNA/context and timer APIs are rejected.
  Handler dispatch owns a tuple snapshot; persistence tagging/reset owns
  function metadata and removes current-list identities under a short CPython
  list critical section. Both normal GUI modes pass with six inspected captures,
  clean final logs and owned process exit; 20 shared-scene app checks pass.
  Repository: 1,679 passes, 21 skips and the unchanged renderer-size failure.
  Live GUI source admission remains closed. See `docs/parallel-bpy-gui-runtime.md`
  and `build/parallel-python-evidence/gui-runtime-20260910/manifest.json`.
  Auth and chat UI callbacks use the bounded bootstrap-owned Main callback
  pump in the opted-in GUI; producers never register its native timer. The
  initial GUI state checks passed but log review caught auth timer rejection;
  the strengthened test now checks delivery and rejects that error.

  Patch `0052` implements an experimental live GUI source controller.
  Main queues immutable JSON and a native handle; the outer window boundary
  resolves existing scene inputs and starts the owned worker lifecycle.
  Status receipts contain native/plain values, and cancellation keeps running
  workers owned until joined. GUI binding never calls the isolated CLI scene
  clearing path. Pending requests keep ordinary Main frames running while
  existing native jobs drain (30-second admission limit). Live GUI QA passes:
  ten native workers, 8.3003 CPU/wall, inspected running/final/reopened pixels,
  undo/save/reopen, cancellation and error attribution. All 20 app checks pass;
  repository has 1,680 passes, 22 skips and the unchanged renderer-size failure.
  GIL-on GUI state checks pass but its paint UI timer reported missing
  active_object during loading; that integration diagnostic remains open.
  BYOK and usage UI results use the shared Main callback pump. Broader bpy,
  native actors and backend integration remain unfinished. See
  `docs/parallel-bpy-gui-submission.md` and
  `build/parallel-python-evidence/gui-submission-20260910/manifest.json`.

  The explicit `parallel_bpy_v1` JSON-RPC capability is available on the
  opted-in GUI only: bounded socket-to-Main handoff, connection epoch/batch-key
  deduplication, active foreground scene checks and status/cancel/release.
  A persistent Main timer is registered before admission for disconnect cleanup;
  foreign disconnect needs no callback-queue slot. Native retained receipts
  survive later local batches (eight slots). Queued starts resolve the submitting
  window ID under its captured window-manager UID and check Scene UID/epoch,
  so a stale floating-window context cannot hide a scene switch. Live RPC QA
  passes with ten native workers, 8.8261 CPU/wall, inspected pixels, undo/reopen,
  dedupe, receipt limits, scene-switch refusal and cancellation/disconnect drain.
  The paint timer uses the supplied view layer if active_object is absent;
  the previous GIL-on GUI load error is fixed and its visual/state checks pass.
  Eleven focused tests and twenty app checks pass. Repository: 1,691
  passed, 23 skipped, one unchanged renderer-size failure. Backend
  tooling, broader bpy/native actors and full-app sanitizers remain open. See
  `docs/parallel-bpy-rpc.md` and
  `build/parallel-python-evidence/rpc-20260910/manifest.json`.

  Patch `0053` adds Material creation/lookup, mesh material slots and native
  whole-value diffuse_color/roughness/metallic access. Main owns immutable
  bindings and ledgers each new ID before node/wrapper preparation. Material
  TLS is optional for mesh-only tasks without creation admission. Worker-native
  writes lease the shared Material identity; Main publication tags shading AND
  evaluated-copy sync/parameters, so live colors update before reopening.
  Slot user counts/relations remain bounded Main operations. Ten live workers
  achieve 6.6305 CPU/wall with inspected colors, evaluated-state checks,
  undo/reopen and deletion/replacement safety. Shared RGBA, protected linked/
  override writes, partial failures and 64-ID limits pass. All 23 app checks and
  the client RPC GUI pass. Repository: 1,692 passed, 27 skipped,
  one unchanged renderer-size failure. Node trees and broader bpy/native actors
  remain open. See `docs/parallel-bpy-materials.md` and
  `build/parallel-python-evidence/materials-20260910/manifest.json`.
  Patch `0054` adds native node-element lifetime tokens and tree/node/socket/
  link retirement hooks. Publication/resolution require existing native ownership;
  tokens alone grant no access or memory pin. Empty registries avoid a mutex in
  ordinary destruction. Standalone metadata tests pass normally and under
  ASan/UBSan and TSan. Real link/node/embedded-tree deletion and dynamic socket
  removal pass in both GIL modes. The live ten-worker material regression passes
  with 8.1094 CPU/wall, inspected pixels, undo/reopen and clean app log.
  Repository: 1,693 passed, 27 skipped, unchanged renderer-size failure plus the
  existing SSO reply race (focused rerun passes). Worker node APIs remain closed.
  See `docs/parallel-bpy-node-audit.md` and
  `build/parallel-python-evidence/nodes-lifetime-20260910/manifest.json`.


- **Config persistence contract** (`mixar/config/config.py`, pinned by `tests/test_config_persistence.py`): the bundled `<install>/5.0/config/mixar.json` is BUILD-GENERATED, READ-ONLY input (backend URLs, environment, update channel) — on Windows the MSI puts it under `C:\Program Files`, where a standard user has no write access, and macOS updates replace the whole `.app`. Every key a running app persists (`ui_mode`, `share_usage_data`, the fallback `device_id`) goes through `add_config` into the per-user overlay `bpy.utils.user_resource('CONFIG')/mixar/mixar.json`, which holds ONLY keys written that way (a copied bundled key would shadow the next build's value forever); reads merge the overlay over the bundled defaults. Never write into `resource_path('LOCAL')`: doing so HUNG the installed Windows build the moment the user clicked "Start with Zen Mode" / "Engine Mode" on the splash — CPython's `tempfile.mkstemp` treats a `PermissionError` on Windows as a name collision whenever `os.access(dir, W_OK)` is true (and there `os.access` only checks the read-only attribute, never the ACL), so it retried `TMP_MAX` (2**31) times on the main thread. `_write_config_file` therefore exclusive-creates its own temp name with a bounded retry and no `tempfile.mkstemp`; a write failure returns False at once and the in-memory value still applies for the session. Dev builds never showed it because `build/<env>/bin` is user-writable.
- **Programmatic layer-override binds owe the layer a finalize**: a COLOR fill layer only becomes vector-using once its channel overrides are IMAGE, so its **Mapping node** is created by the node check that `update_layer_channel_override` runs. Builders bind overrides under `mp.halt_update = True`, which blocks that callback — so every one of them (`layered_build/pbr_layer._bind_prepared_maps` for MatGen/manifest and imported-glTF layers, `moodboard/core/lookdev360_paint_integration.add_lookdev360_fill_layer` for Texture Gen) must call `core/node/check_nodes.finalize_layer_channel_overrides(layer)` AFTER restoring `halt_update`. Reconnecting alone is not enough: the image textures come out wired straight to the layer's UV input, and a generated material's UV offset/rotation/scale (incl. the builder's coordinated `uniform_scale_value` tiling) silently does nothing. Pinned by `paint/layered_build/tests/test_generated_layer_mapping.py`.
- **Handler pattern**: depsgraph handlers set flags → `bpy.app.timers` do the work. Never do heavy work (or property writes) in draw callbacks.
- **Internal node groups hidden from the Properties socket menu**: the paint system creates many helper `ShaderNodeTree` datablocks (`Mixar <mat>`, `~yP Layer/Mask/Modifiers ...`, `~yPL ...`, `~TL ...`); Blender's Properties-editor socket link menu (the dot next to a shader socket, e.g. World > Surface > Color) lists every shader group, so these leak in and pile up as layers are added. C++ overlay `src/source/.../space_node/node_templates.cc` filters them via `node_group_is_mixar_internal` in `ui_node_link_items`, keyed on prefixes `~yP`/`~TL`/`Mixar ` (alongside Blender's existing `.`-prefix hide check). Blender's own `.`-prefix hide convention is NOT viable — dozens of name-based `.startswith` lookups depend on the current prefixes, the `~yPL` groups are appended **by exact name from a bundled `lib.blend`**, and saved `.blend` files depend on the names. (The node-editor Add > Group menu is a separate Python code path and is left as-is.)
- **Singleton + daemon threads** for persistent connections (ConnectionManager WebSocket). Background threads must not touch `bpy`; marshal to main thread via timers.
- **Network contract**: never hand-roll `verify=`/`proxies=`/`sslopt=` at a call site — trust and proxy are process-wide (startup phase 2) so all five bundled clients (`requests`, `httpx`, `urllib`, `http.client`, `websocket-client`) agree. Catch `requests.exceptions.RequestException` (or the client's equivalent) and route it through `classify_network_error` + `log_network_failure`; generic "Unable to connect" strings are banned (pinned by `tests/network/`). Explicit CA bundle = plain OpenSSL with `SSL_CERT_FILE`/`REQUESTS_CA_BUNDLE`/`WEBSOCKET_CLIENT_CA_BUNDLE` exported; otherwise `truststore`; Linux without a system bundle falls back to certifi. PAC and SOCKS are unsupported by design.
- **DRW offscreen passes reset the region framebuffer viewport/scissor** — capture and restore manually or the region renders black.
- **Custom C region keymaps must register in the addon keyconfig** (Python side), not via C `WM_keymap_add_item` — GUI keyconfig preset reload wipes C-registered items.
- **Project-file drop contract**: `.mixar` is classified as `FILE_TYPE_MIXAR`, not `FILE_TYPE_BLENDER`; `editors/space_api/mixar_file_drop.cc` therefore registers an explicit whole-window dropbox that routes projects to the standard Open / Link / Append choice.
- Safety contracts: backend-authoritative option lists fail closed (empty list → disabled, never resurrect hardcoded services); feedback locks only after confirmed 2xx; BYOK keys are transient `SKIP_SAVE` fields; terminal queue states release large payloads but keep lightweight history.
- Multi-view/turnaround submits **refuse loudly** rather than silently degrading to a single image (terminal `ValueError` reaches the agent verbatim).
- **Character component detail contract**: Box Mask / multi-loop Lasso Mask / Magic Select results stay packed SAM3 masks on their source image and become editable named components (`moodboard/core/character_components.py`). SAM3 refinement runs loop-by-loop and every returned mask is intersected with the authoritative user lasso (`core/mask_guidance.py`); the source artwork is never mutated. Detail generation fails closed unless the catalog-selected `image_gen` model advertises mask guidance and ≥2 reference images, then submits one queue job per component with ordered `reference_image_roles` (`component_cutout` + lossless `selection_mask`, optional `full_context`); never hardcode an image-model slug. Scene Segment polling is single-flight per uploaded image with a 120s terminal deadline on the shared HTTP executor — never register timers from raw worker threads. Debug mask preview cards are hard-disabled via `COMPONENT_DEBUG_MASKS_ENABLED = False` (`core/component_debug.py`).
- **Moodboard annotation contract**: freehand annotations are non-destructive normalized vector strokes owned by a moodboard image (`core/annotation_geometry.py` for transforms), persisted in the `.blend`, rendered inside the image's scale/rotation/flip transform; one stroke per non-blocking draw action, visibility toggle / undo-last / undoable clear, deep-copied on duplicate — never mutating source pixels or generation-reference pixels. The toolbar's Annotate popover is hidden for now; a direct Multi-Lasso Mask button takes its slot.
- **World Labs client contract**: World Labs is a catalog-only Gaussian-splat capability, **not** a synonym for ordinary scene generation. The live catalog owns the enabled model plus the `mode` and `lod` schemas; the panel and the agent-direct operator fail closed when those rows are unavailable. There is no bundled test model or fixture asset path. World result downloads, including the optional panorama, happen off Blender's main thread; only packed datablock creation and import run on the main thread. SPZ RUB→RDF conversion must rotate all supported degree 1–4 spherical-harmonic coefficients with the geometry before writing KIRI's channel-major PLY fields.
- **Model Gen mesh naming**: image-to-3D / model-gen / text-to-3D imports name the resulting mesh — priority **explicit agent name → input image name → prompt slug** (`derive_model_name` in `moodboard/core/generation_enqueue.py`, prompt slug mirrors the backend imagegen `_derive_image_name_from_prompt`). Every provider path attaches `make_model_rename_on_imported(name, front_zrot)` → `model_io.rename_generated_model`, which also **normalizes placement** (apply transforms, origin to bbox bottom-center, move to world origin) and **orientation** — `model_front_zrot(slug)` returns a world-Z rotation so every engine's front faces **-Y** (Tripo imports facing +X → -90° correction; Hunyuan/Trellis/Rodin assumed already -Y). Single mesh is rotated then baked by transform_apply; the Trellis assembly is rotated via its root Empty then re-grounded. Only the `model_3d`-capable operators (`model_gen_ops`, `image_to_3d_ops`) pass a non-zero rotation — Pro/Rapid are always Hunyuan (-Y). Two provider shapes: Hunyuan/Tripo return a single mesh (renamed + normalized); **Trellis** returns a mesh parented to an Empty — the mesh takes the name, the Empty becomes `empty_<name>`, the hierarchy is KEPT (unlike `post_import_rename_and_setup`, which deletes empties) and the whole assembly is grounded via the root Empty in world space. Wired at ALL FIVE enqueue entry points: `model_gen_ops` (consolidated tab), `image_to_3d_ops` (UI + agent `_execute_direct`, `name` prop), `hunyuan_ops` (Pro via `enqueue_pro_job` + Rapid direct/queue, `name` prop), chat `generate_ops`, and the moodboard inference-graph `node_execution._run_model_3d` (via `_result_hook`, which calls `rename_generated_model` and binds the node asset to its RETURNED final name — collision-safe). `rename_generated_model` returns the final mesh name. Backend: `model_3d`/`image_to_3d`/`hunyuan_rapid` specs expose an optional `name`; `enqueue_generation` defaults it (agent name → `image_name` → prompt slug) alongside the imagegen block. Naming is client-applied at import — no provider-adapter/response changes. **Material finalize**: the same post-import step also runs `model_io.finalize_generated_material(mesh_name)`, which for each material (a) renames it to the mesh base (`<mesh>`, indexed `<mesh>_2…` when several), (b) renames its Base Color / Normal images to `<mesh>_basecolor` / `<mesh>_normal`, and (c) **splits the packed metallicRoughness map**. Blender's glTF importer wires that packed texture through a `Separate Color` node (Green→Roughness, Blue→Metallic); the split resolves **each** of the Roughness/Metallic inputs INDEPENDENTLY back to its (image, channel) — handling a shared Separate Color node (Hunyuan/ORM) AND two different ones (Tripo) — and creates two standalone grayscale Non-Color images (`<mesh>_roughness`/`<mesh>_metallic`, packed into the .blend) wired straight into the BSDF. Channel index comes from the actual link sockets; a `_describe_input` diagnostic logs the exact node chain when an input can't be resolved (e.g. an intermediate Math node). Each Separate Color node + packed texture is deleted only where nothing else uses it — **ORM-safe** (an ORM node's Red output still feeds occlusion via a glTF Settings group, so it stays; occlusion/AO left as-is). No-ops on scalar/already-separate maps or a no-pixel image. `finalize_generated_material` RETURNS the `{basecolor,roughness,metallic,normal}` images of the first textured material. **Paint-layer conversion**: for EVERY textured import, `moodboard/core/imported_pbr_layers.convert_imported_material_to_paint_layers(mesh_name)` runs `finalize_generated_material` (safe: leaves a clean plain material as fallback), then — if maps are present — rebuilds that material AS the Mixar paint layer system (`bpy.ops.layers.create_material(create_default_layer=False)` wipes the glTF node graph in-place; the extracted Image datablocks survive) and binds the maps into ONE fill layer via `paint/layered_build/pbr_layer.build_pbr_layer_from_images` (correct channel slots incl. tangent-normal → `source_1`). Untextured/geometry-only meshes stay plain (deliberate). This is the hook end-step for model-gen, re-texture (PBR gen/Texture Edit), and retopology; the plain-BSDF split is now just the fallback. **Re-texture imports** (PBR Generation `pbr_generation`/`tripo_texture`, and Texture Edit `hunyuan_texture_edit`) get a variant hook `make_texture_reimport_on_imported` → `rename_imported_object` (name only, from the source mesh name) + `finalize_generated_material` — but NOT placement/orientation normalization, since these re-texture the user's OWN mesh and must keep its pose. Wired in `pbr_gen_enqueue.enqueue_pbr_texture_job` (interactive + agent), `texture_gen_ops` (Texture Edit), and the node-graph `_mesh_result_hook` (PBR_GEN only). **Retopology** already had `on_imported` hooks (`_retopology_on_imported` / `_make_tripo_on_imported` in `hunyuan/core/retopology_enqueue.py`) doing `_low` rename + origin normalization + smart-UV; they now ALSO call `finalize_generated_material` on the result (`post_import_rename_and_setup` returns the final name), so a BAKED Tripo retopo (`tripo_bake=True`) gets its material/images cleaned + packed map split — no-op for geometry-only retopo. (The node-graph mesh-continuation RETOPOLOGY path via `_mesh_result_hook` is separate and still does neither `_low` naming nor finalize.) (Texture Gen's separate `pbr_gen`/lookdev360 mode imports no mesh — already separate paint-layer images — so gets nothing.)
- **Character Parts** is a DB-driven capability split: backend migration `a9e4c1d7b3f2` moves the `scene_gen` service (key/job_type/feature_key frozen) under a new `character_parts` capability, so the Scene Gen tab drops to one service and the catalog-only Character Parts tab (Segments to 3D) appears — revertible from the DB alone. Segmentation tools surface results via `sidebar_ui_helpers.focus_segments_panel()`.
- **Director safety contract**: shots reference native Blender scene/camera/timeline/output state instead of copying it into a second editable source of truth; the C++ surface only reads Director RNA and invokes Python operators, so directing behavior is never duplicated natively.
- C++ overlays of note: `rna_main_api.cc` (kill preview jobs before `bpy.data.*.remove()` frees IDs), `py_capi_utils.cc` (per-thread GIL check), agent-bubble window lifecycle in `wm_files.cc`/`wm_window` (bubble windows never serialized; GHOST pointers invalidated on close AND free).
- `mixie_chat_free()` clears process-global caches and runs for ANY freed Main (including temp Mains) — any new global cache cleared there needs a self-heal check on the draw path.

## Self-Update (`modules/common/updates/`)

Mixar updates itself: one **Restart & Update** click closes the app,
applies the release installer, and reopens it. The downloads page is the
fallback, not the default. Full write-up: `docs/seamless-updates.md`.

- **Flow**: `/updates/check` → stage the installer in the background →
  toast with **Restart & Update** → confirm (with unsaved-file handling) →
  spawn a **detached helper** → quit → helper waits for our PID, installs,
  relaunches → next startup reads the helper's `update-result.txt` and
  toasts the outcome.
- **Staging lives in `%ProgramData%\Mixar\Updates` on Windows**, and that
  is the whole point of this design. The previous native-restart attempt
  staged in the per-user temp dir; a per-machine MSI runs elevated, and a
  standard user whose UAC prompt is answered with *another* admin account
  leaves `msiexec` unable to read the file. `%LOCALAPPDATA%` is a
  fallback and is flagged (`StagingDir.shared == False`), never the first
  choice. macOS/Linux stage per-user, which is correct there.
- **The installer is only trusted twice over**: the download is renamed
  from `.part` to its final name only after the backend `sha256` matches,
  and `core/verify.py` then compares its signature to the **running app's**
  (Authenticode subject / codesign Team ID) — so a certificate rotation
  needs no client release and an unsigned dev build degrades to
  checksum-only instead of refusing to update. `REJECTED` blocks;
  `UNVERIFIED` logs.
- **The helper must not live in the install directory** (the MSI replaces
  it) and must outlive us: generated into the staging dir and started in a
  **hidden console** (`CREATE_NO_WINDOW`, breakaway-from-job when allowed /
  `start_new_session`) — never `DETACHED_PROCESS`, whose console-less cmd
  makes every wait-loop child (tasklist/find/ping) open its own visible
  window. Windows elevates
  explicitly via `Start-Process -Verb RunAs` (falling back to plain
  `msiexec`); macOS mounts the DMG, verifies, `ditto`s the new bundle
  **next to** the old one and exchanges them with `mv` — never overwriting
  in place, and always installing over the *running* bundle's path rather
  than the DMG's own name. Every failure path still relaunches: a declined
  UAC prompt leaves the user on the old version, never with nothing.
- **Install paths carry no version, by contract** (pinned by
  `tests/test_update_packaging_paths.py`): `C:\Program Files\Mixar` with a
  WiX UpgradeCode derived from `"Mixar"`, and `Mixar.app` inside the DMG.
  The UpgradeCode used to be derived from the version-stamped install
  directory, so a 3.3.x → 3.4.0 MSI installed *beside* the old build
  instead of upgrading it. `packaging.cmake` generates `<Upgrade>` rows for
  every legacy per-minor UpgradeCode (`mixar_legacy_upgrades.wxs`,
  referenced from `WIX.template` via `MIXAR_LEGACY_UPGRADE_MARKER`) so
  existing installs migrate on the first upgrade.
- **One toast id, rendered from state** (`core/toasts.py`): available /
  downloading / ready / failed are renderings of the same toast, and a
  dismissed toast is never resurrected by a progress tick. Self-install
  unavailable (Linux, read-only install, App Translocation, a release with
  no installer or no checksum) swaps the primary button back to the
  browser download.
- **The toast announces; the badge carries.** No Skip button — the badge
  is permanent and re-opens the toast, so a version is announced at most
  twice: available, then READY (`install_flow._announce_ready`, the one
  announcement that survives dismissal). `.mixar_announced_version`
  (`<version>=available|ready`) records that we told them, not a user
  decision. **The gate covers the toast only — staging always starts**,
  or a later Restart & Update is slow. Forced and interactive checks
  always toast.
- **A quit that doesn't happen is recovered, not waited out**: after
  `apply_and_restart` schedules the quit, a 15s watchdog (timers stop
  during real teardown, so it can only fire if the quit failed or is
  blocked) kills the waiting helper via its kept `Popen`, returns state to
  READY with the staged installer intact, and toasts "Update paused —
  click Restart & Update to try again".
- **Progress is visible where the user is waiting on it**: the badge
  (`badge_label`) always shows "Downloading 45%" / "Restart to Update" /
  "Updating…"; a percentage reaches a toast only after Restart & Update
  (`push_downloading_toast`, live figures + Cancel). The availability
  toast carries none, so `_progress_tick` re-pushes the toast only while
  `install_requested` and otherwise redraws the badge alone.
- Operators stay thin — decisions live in `core/install_flow.py`
  (`plan_restart`, `apply_and_restart`) so they are testable under the
  `bpy` mock. Config: `mixar.json` → `updates.{channel,check_delay_seconds,auto_download,downloads_url}`.

## Repo Docs Map

`README.md` — public build-from-source guide and licensing. `CONTRIBUTING.md` — contribution status, development rules, and the **branch naming table** (use the most specific prefix: `feature/`, `bugfix/`, `chore/`, `refactor/`, `task/`, …). `AGENTS.md` — mirror of this guide; keep shared facts in sync. `docs/enterprise-network.md` — IT-facing contract: domains/ports, TLS inspection, proxy settings, `NET-*` support codes. `TESTING_GUIDE.md` — one-off manual test plan for the chat streaming fix (not general testing docs). `docs/seamless-updates.md` — the self-update flow, why Windows staging lives in `%ProgramData%`, and the manual cases CI can't cover. `docs/render-job-contract.md` — why the agent's final render never blocks scripts or the UI, the thread rules that do hold, and the splat path's separate Lock Interface requirement.

**Node binding ownership (implementation under validation):**
`BLI_mixar_node_bindings.hh` gives each task one metadata reference per node
tree. Shared-tree peers survive another task's release; the last release
reclaims child metadata. These references do not pin Blender memory: native
deletion/scene replacement invalidates every token immediately, and stale
release cannot affect a replacement. Callers must drain records/callbacks
before releasing bindings. Standalone lifecycle/contention sanitizer checks
pass; the expanded actual-tree diagnostic passes in both GIL modes (42.39s) in the separate development build. Worker node
RNA operations are described below.

**Parallel build slots:** `MIXAR_PARALLEL_BUILD_SLOT=development` selects
separate generated source/cache/app paths for the experimental variant, allowing
the existing test app to stay running. Empty slot preserves previous paths;
invalid names and slots on the default variant fail before overlay/cleanup.
Both build and clean wrappers derive their selected paths from `settings.sh`.

**Worker node bridge (validated experimental slice):** Patch 0055 adds bounded Main-dispatched
Material shader-node creation, collection access, socket values and link edits.
Workers adopt Main-owned RNA records; every element validates native owner/epoch,
lifetime token, current tree membership and refined RNA type before native use.
Socket values are snapshots. Registered Python node callbacks are rejected.
Initial native node types: Value, RGB, Math, Emission, Principled BSDF and Material
Output. Shared graph edits are serialized Main actions while independent script
computation/native operations remain parallel. Ten-worker shader rendering,
shared socket writes, linked-data rejection, stale deletion and native node-group
migration checks pass. The live GUI proves undo/redo and save/reopen with inspected
captures (6.1529 aggregate CPU/wall). This is script overlap, not simultaneous
native graph mutation; broader bpy/native actor coverage remains open.


**Pre-dispatch publication (validated):** Script sessions publish pending
worker journals and creation ledgers inside each admitted Main dispatch barrier,
before the action. Frame and dispatch publication share revision cursors. Hook
failures prevent the action; owner/epoch are revalidated afterward, and withdrawn
requests never publish. This prepares native socket-value access; node values
still use the Main bridge until that subsequent stage is implemented. The
expanded dispatcher probe passes normal, ASan/UBSan and TSan runs; 26 app checks
and the inspected live ten-worker node GUI regression pass.


**Native socket values (validated experimental slice):** Patch 0056 moves Value Float and RGB
Color output storage to per-Material native leases. Retained bindings validate
owner/epoch, native tokens, current membership and exact type identity. Numeric
copies return snapshots; only Main publishes dirty socket caches/invariants at
the next protected dispatch/frame/finalization boundary. Linked/override writes
and registered callbacks remain rejected. Batch receipts from the background
source runner include native value counts and peak writer-lease overlap. Other
socket types keep the Main bridge. Checked journal admission refuses untrackable
writes before storage changes. The final build passes 29 app checks and both
GUI scenarios: independent writer leases overlap (peak eight), one shared owner
serializes (peak one), evaluated values update during work, warm native renders
match Main RNA renders exactly, and undo/reopen plus stale/moved-node rejection
pass with inspected artifacts. Full-app sanitizer validation remains open.

**Checked mutation journals (validated experimental slice):** Native mesh translation,
transform, bulk coordinates and indexed coordinates now reserve their change
record before touching storage; material color/roughness/metallic do the same.
Owner-attributed Main actions reject admission before invoking their callback.
A full journal refuses a new owner without poisoning existing records; an already
incomplete journal refuses further journal-attributed task writes. Reads remain available. Native
mesh callers without a task journal still own explicit dependency publication.
The fixed in-app diagnostic injects full and previously overflowed journals around
ten workers and checks unchanged geometry, object transforms, materials and nodes.

**Transient native retirement (validated experimental slice):** Native mesh, material
and socket waits now treat Retiring like Conflict: both refusals precede data
access, so only admission is retried. Each attempt resolves the handle again;
retired handles and changed epochs remain terminal. Cancellation/deadlines still
bound the wait. Retirement release does not currently notify the access
coordinator, so the existing 10 ms bounded wait also serves as the retry wakeup.
The fixed diagnostic holds retirement open around all three native APIs and
checks timeout, cancellation after waiting, unchanged data, and recovery.
Conflict counters include both transient admission refusals.

**Native numeric shader inputs (experimental, validated):** The Material lease
path now accepts standard float/color/vector inputs and outputs, with exact RNA
socket type identification and native datatype/subtype/dimension revalidation.
RNA hard ranges are preserved separately from UI bounds; array reads return
owned tuples. Checked journal admission precedes storage and soft-range repair,
with existing Main-only socket cache publication. The first validation matched
all 126 Main-RNA numeric assignments on the original six node types; ten-worker input/output stress, warm shader
render parity, live evaluated values, undo/redo and save/reopen passed. This
expands native value access; current type admission is described below.


**Native shader type admission (experimental, validated):** The worker node
bridge replaces name lists with native registry identity, static ShaderNode RNA
ancestry/backpointer and rejection of Python registration/API callbacks. Alias
resolution and admission run on Main before RNA poll/init. Native numeric values
still use Material leases; graph creation/updates still run inside Main barriers.
The built app catalog passes all 98 registered ShaderNode types and 489 numeric
sockets (including 2D vectors and specialized vector subtypes), with ten workers
creating/removing nodes and rejecting retained deleted sockets. Legacy Glossy
alias creation and cached vectors across operation updates pass. The GUI proves
Mapping/Noise shader pixel parity with Main RNA, CPU overlap, undo/redo and
reopen; Python subclass creation is refused before poll/init, and custom-node
graph access remains refused. General bpy, other node trees, pointer properties,
OSL compilation, and native parallel graph CRUD remain outside this validation.


**Worker node collection iteration (experimental, validated):** Iteration of
nodes, inputs, outputs and links captures bounded membership in a single Main
action. Only adopted lifetime-checked element references reach a Python tuple
iterator; no native RNA cursor survives a worker yield. Additions require a new
snapshot and deleted elements raise on access. Ten-worker deletion-inside-loop
cases pass in both GIL modes, including node/socket/link order and retention; a
peer replace-after-snapshot case passes. Oversized and partially constructed
snapshot failures preserve existing handles. The GUI resumes retained iterators
after node deletion and movement, rejects stale access and proves undo/reopen;
procedural render parity remains intact. Membership snapshots cap at 512 items
and share the existing task binding budget. Full-app sanitizer proof is pending.


**Selective RNA alias invalidation (experimental prerequisite):** The owned
weakref registry can visit a retained weakref snapshot without consuming owner
tracking; callbacks/decrefs occur outside its mutex and new owner generations
are excluded. `BPY_rna_invalidate_address` runs on Main with batch exclusion,
compares owner/address values and invalidates matching registered RNA wrappers
while preserving unrelated elements. Callers retain native storage through successful
invalidation. This is groundwork for deferred native link retirement; graph
remove/clear still use the Main bridge. The fixed app diagnostic checks two
independent aliases to one link and surviving aliases to another link. Registry
ownership, callback reentrancy/error propagation and referent-death tests pass
with both Python ABIs and helper-level ASan/UBSan/TSan. The rebuilt app passes
12 focused checks, including alias diagnostics in both GIL modes, plus the
ten-worker GUI regression with
inspected renders, undo/redo, stale/moved sockets and save/reopen. Direct
constructor/cast registration still needs an audit before
all Main aliases are covered. Full-app sanitizer and native graph mutation proof
remain open.


**RNA structure constructors (experimental, validated):** Structure
`__new__`/`__init__` now participate in legacy RNA admission. A direct
`bpy_struct(existing)` copy registers its native owner before publication;
internal capsule factories retain their existing registration epilogue.
Initialized wrapper identity cannot be changed: repeated initialization with
the same owner/type/address is idempotent, while repointing is refused before
any mutation. New copies of invalid pointers are rejected. This closes the known direct
structure cast path for link aliases; property/array constructors and other
wrapper families still require their own audit. Native graph deletion is not
yet enabled by this patch. The rebuilt app passes 18 background checks,
including cast alias invalidation in both GIL modes. An isolated no-GIL GUI
rejects all three constructor entry forms from ten foreign threads; the live
node-authoring GUI regression also passes with inspected viewport/render
artifacts, undo/redo and save/reopen.


**Practical parallel benchmark comparison:** The standalone suite in
`src/scripts/mixar/modules/space_mixie_chat/tests/practical_parallel` uses schema
v2: identical isolated source batches with the GIL enabled versus disabled.
Executable/fixture/manifest hashes, worker count, observed GIL state, scene parity
and complete repetitions must agree before worker/process ratios are reported.
Normal Main-thread and stock Blender execution are separate references, never
speedup numerators because their startup and timing boundaries differ. Legacy
schema-v1 process ratios are invalid for parallel speedup. This measures GIL
removal under the audited runner; GIL-on native leaves can still overlap, and
`--jobs` changes total work, so fixed-work worker scaling remains a separate test.
See the suite README for timing boundaries and validation.


**Native link removal (experimental, validated scoped path):** Worker `links.remove`
and `links.clear` detach links under the owning Material write lease, retire
node-element tokens and dirty only tree-local caches. Native eligibility checks
local ordinary Material ownership, tree/token/membership, endpoint membership,
and absence of Python node callbacks. A fixed per-task queue retains up to 2048
detached allocations; capacity and checked journal admission precede mutation.
Main drains registered aliases before invariant publication and queued actions,
then frees allocations. On snapshot-allocation failure, whole-tree wrapper
invalidation is an allocation-free fallback and publication reports failure;
reentrant finalizers cannot enter RNA during invalidation. Empty clear is a
native no-op. Counters separate native calls, removed/freed links and overlapping
write leases. Creation and other graph mutations retain their Main bridge.

Native link validation (2026-09-10): 23 background app checks and three GUI
scenarios pass. Independent Materials reach ten overlapping native writer leases;
a shared Material peaks at one. Removed/freed counts agree (20000/2000). Thirty
retained Main aliases become invalid; warmed native renders match RNA edits pixel
for pixel, including undo/redo and save/reopen. All 15 GUI images were inspected.
Root suite: 1734 passed, 55 skipped, two unchanged-develop failures (SSO timing,
passing a focused rerun; existing 539-line feedback renderer). Evidence lives in
`build/parallel-python-evidence/native-links-20260910/manifest.json`. Full-app
sanitizers and forced allocation-failure cleanup remain unverified; arbitrary
bpy concurrency remains the active goal. The original testing app is preserved.


**Cancellation admission (validated on macOS in both GIL modes):** `parallel_source_policy` rejects
stop-catching handlers (TimeoutError, InterruptedError, Exception, BaseException,
bare or dynamic types) before any batch worker launches. Exact safe leaf catches
remain supported; their names and the owned print sink cannot be rebound in any
source scope. Finally permits only literal local assignments, pass, and one
literal string per print (1024 UTF-8 bytes); all lexical cleanup blocks together
are capped at 128 statements. No loops, calls to user/bpy code, return, raise,
attribute stores or augmented assignments are admitted in cleanup. Latched
execution stops retain cancellation/deadline attribution over cleanup failures.
Trace checks run on executable line events, excluding generator-close
call/exception/return events whose errors CPython can ignore. Admitted generator
expressions have no finally bodies; user-defined generator functions/finalizers
are outside source admission. Entry/finish still check empty scripts.
Admission errors carry `unsupported_cancellation_control`, filename and line;
GUI preflight uses the structured completion receipt even before launch.
`MIXAR_PARALLEL_GUI_GIL_CONTROL=1`, only with the existing explicit GUI opt-in,
keeps the GIL for matched lifecycle tests with the same runtime/ownership path.
Python finally is best effort: trace-exception placement can skip cleanup.
Native join and ownership release do not depend on user finally running; normal
bounded cleanup is validated separately and skipped stopped cleanup is recorded.
This is a bounded Python unwind contract, not a hard wall-clock timeout for
native calls, native destructors, allocation or process scheduling. Internal
trusted diagnostics bypassing source admission remain cooperative.
Replayable source and GUI/RPC cancellation scenarios verify attributed failure,
bounded join, ownership release, subsequent batches, undo/redo, save/reopen and
cancel followed by normal process exit. Evidence and measured latency boundaries
are recorded in `build/parallel-python-evidence/cancellation-admission-20260910/`.
No watchdog termination counts as successful cancellation.


**Shared-scene parallel acceptance suite:**
`src/scripts/mixar/modules/space_mixie_chat/tests/parallel_acceptance/README.md`
documents the explicit `run.py` gate. It combines existing native, policy,
transport, real-app and GUI tests with seeded shared/private resource contention,
1–64 worker fixed-work scaling, 0/65 rejection, attributed partial failure,
cancellation interception, repeated same-process GUI undo/redo/cancel/recovery,
practical scene parity and component ASan/UBSan/TSan checks. Quick and full
profiles retain manifests, process logs, receipts, JUnit and geometry evidence;
skips, missing checks, watchdog kills and runtime/source drift cannot pass.
Run against a frozen experimental bundle; inspect GUI/render images separately.
Component sanitizers and 50-batch soak do not certify arbitrary bpy, full-app
race freedom, platform parity, hard native preemption or per-agent transactions.
The soak retains capture attempts and rejects blank framebuffers; actual owned
process exit is checked. Input-name reuse cannot overwrite earlier probe evidence.

Paused-branch full validation at `e587a7b8d`: all 343 tests passed with unchanged
source/runtime hashes, including 60 practical executions, 28 fixed-work scaling
runs and 50 same-process GUI batches. The earlier cancellation hangs did not
recur; Python finally remains best effort and practical speedups remain limited.
See `docs/parallel-bpy-paused-e2e-validation.md` for receipts, visual review and
the remaining coverage boundaries.


**Internal callback stop boundary:** Execution scopes track
the prepared source code and its nested code constants by identity. Only these
source LINE events deliver stops; internal weakref callbacks/helper frames are
excluded even with matching filenames. This prevents an ignored callback
exception from removing the worker's trace. The native deterministic probe
checks 64 WeakSet/custom weakref callbacks, pending cancel/deadline, subsequent
source interruption and real join. Source admission's class/finalizer/callback
restrictions remain essential; arbitrary helper/native blocking stays
cooperative. See `docs/parallel-bpy-callback-stops.md`.

Frozen callback-stop validation: 224 selected acceptance checks passed in both
GIL modes across source, GUI and local RPC; ownership/recovery/undo/persistence
and cancel-then-quit passed with no current-run watchdog termination. All 53
PNG artifacts were reviewed (33 distinct pixel sets). Python finally remains
best effort; a skipped stopped finally was recorded, and normal bounded cleanup
passed independently. Full receipts and limits are retained in
`build/parallel-python-evidence/callback-stops-20260910/REPORT.md`.
