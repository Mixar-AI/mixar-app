<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# `space_mixie_chat` — Plugin Agent Client Architecture

The client is both the agent UI and its Blender execution arm. All desktop agent traffic uses one authenticated JSON-RPC WebSocket. The full command/replay contract is in the private `docs/modules/agent-websocket-migration.md` document.

## Transport and module map

- `common/agent_rpc/client.py`: shared settings/command facade; UUID mutation receipts and explicit uncertainty.
- `core/jsonrpc_client.py`: connection state and callbacks; `socket_connection.py` owns reconnect/handshake, `socket_dispatch.py` routes incoming methods, `socket_requests.py` correlates responses/deadlines.
- `socket_writer.py` and `socket_queue.py`: connection-scoped bounded writer, independent of reads.
- `socket_reauth.py`: same-user token rotation; `jsonrpc_auth.py` shares refresh synchronization.
- `composer_send.py`, `chat_payloads.py`, `turn_transport.py`: shared outgoing context and chat/input selection. Answers carry native interrupt IDs; open-run interjections settle through command receipts.
- `turn_events.py`: bounded main-thread inbox for starts, slot payloads and terminal records; per-turn sequence deduplication and replay. Each buffered frame released by a sequence gap shares the normal drain budget so Stop can run between batches. `turn_cursor.py` persists the rendered cursor with the scene transcript.
- `queue_processor.py`, `slot_processor.py`: typed payload/state updates and slot rendering shared by both chat surfaces.
- `main_thread_executor.py`, `executor.py`, sandbox modules: existing script execution and safety boundaries.

`instance_id` identifies the process, `session_id` the scene conversation, `run_id` background work spanning turns, `turn_id` one delivery stream, and `bubble_id` a rendered message. New Chat/file teardown fences late events from the previous session. Script responses never replay scene-changing execution.

Requests require `agent_ws_v1`; no HTTP fallback exists. Agent settings, feedback, chat and questions share the socket with tools and `llm.request`. Login/refresh, generation and other non-agent HTTP APIs remain separate. One sequenced `turn_end` completes a delivery stream; reconnect status uses the last applied cursor and reports unavailable history explicitly.

## Main-thread executor — the linchpin

**File:** `core/main_thread_executor.py`. The most subtle file in the plugin.

The contract: scripts arrive on the WS receive thread; `bpy` runs on the main thread. The executor bridges them via a queue + a `bpy.app.timers.register`-driven timer.

```
WS receive thread                Main thread (Blender event loop)
─────────────────                ─────────────────────────────────
on_script_execute()
    │
    ▼
queue_script_request()           bpy.app.timers.register(_process_one_request, 0.01)
    │
    ▼
_request_queue.put((id, script, tool, session))
                                 ──── 10ms later ────
                                 _process_one_request()  [B3 outer guard]
                                     │
                                     ▼
                                 drain_pending_events()  (agent stream first)
                                     │
                                     ▼
                                 wait for execution gate (50ms post tool_start)
                                     │
                                     ▼
                                 take the next ready request from script_lanes
                                     │
                                     ▼
                                 render_gate: refuse mutations while rendering
                                     │
                                     ▼
                                 [B3 inner guard around the rest]
                                     │
                                     ▼
                                 switch bpy.context.window.scene → target
                                     │
                                     ▼
                                 ScriptExecutor.execute(script)   ← see "executor" below
                                     │
                                     ▼
                                 restore original scene
                                     │
                                     ▼
                                 jsonrpc_client.queue_response(id, result)
                                     │
                                     ▼
                                 log unavailable/rejected if writer cannot accept
```

### Defensive layers

| Layer | Why |
|-------|-----|
| **B3 outer guard** (`_process_one_request`) | Blender's `bpy.app.timers` silently eats exceptions; without this, one error kills the timer forever. We catch + log; in-flight request still gets an error response. |
| **B3 inner guard** (`_execute_dequeued_request`) | Once we've dequeued a request, any exception before `queue_response` would leave the server's `tool_use` without a `tool_result`. Inner try sends an error response on failure. |
| **B8 queue-full** | `_request_queue.put_nowait` raising `Full` triggers an explicit error response to the server, not a silent drop. |
| **Connection-scoped response writer** | `pump.respond` attempts one response per request; its bounded writer reports acceptance or refusal. Disconnected results are recorded as unavailable and are never sent across a new connection's fence. Acceptance is not a delivery acknowledgement. |
| **Deferred completion** | `preview_deferral` parks the request while the native render runs. The original scene's step stays RUNNING and its history closes on the terminal result. Only `done` succeeds; timeout/cancellation never releases a still-live native reservation. |
| **Render guard** | `render_gate` checks native render coordination before routing. Mutations immediately fail with `render_in_progress`; reviewed read-only tools, including `_workspace_status`, can run. It never holds a lane until the render ends. |
| **Inspection previews** | `inspection_preview_v1` extends the same native job to solid/material view/focus captures. `inspection_preview` owns temporary camera/world/lights and render visibility until pixels and labels are collected; cleanup runs on complete, cancel, lost job and failed preparation. Camera copies preserve the user's camera transforms and data. Results keep the inspection `image_base64`/focus/labels contract. No worker process is launched. |

| **Scene routing per session** | The backend addresses every script with a `session_id`. The constant `agent:<connection>` (or empty) session is **non-pinned**: it matches no scene and runs against the user's active window scene (normal / sandbox mode). Any *other* non-empty session is a **per-scene** target — the user's main scene's `mixie_session_id` (a UUID) or an `agentlane:<parent>:<n>` lane scene (scene-build mode). Per-scene: switch `window.scene` to the matching scene, execute, restore — all in one timer tick (no redraw, no flicker). Prefix helpers live in `constants.py` (`is_non_scene_routing_session`, `is_lane_scene`). |
| **Per-scene hard-fail** | If a per-scene session resolves to **no** scene, the script is **rejected** (error response `no scene for session <id>`) instead of silently running in the active scene — that fallback could clobber the user's work in the wrong scene. Non-pinned `agent:`/empty sessions keep the active-scene-follow behavior. |
| **Foreground-scene restore** | A per-scene call records the scene UID of each open window before execution. Cleanup restores every displaced window, including when the script began on its target or renamed the tabs. If the original scene was removed, the router uses the tracked foreground scene or another surviving user tab. A native preview can release its pin before starting the render thread. |
| **Execution gate (50ms)** | `_execution_gate_until` defers script running by 50ms after `tool_start` so the chat UI has time to render the planning bubble *before* the executor blocks the main thread. Set via `gate_execution(0.05)`. |
| **Session-not-active guard** | Narrow race where `load_pre` flushed the session between queue and execute — drop the script and ack the server with an error. |
| **Asset prefetch hold** (`core/script_prefetch.py`) | Heavy texture-apply scripts (`create_layered_material`) embed their asset URLs in the script text. `queue_script_request` starts downloading them immediately on the WS thread (daemon threads, global 8-slot semaphore); `_process_one_request` holds the dequeued script in `_held` — one cheap `ready()` check per tick, UI fully responsive — until the cache is warm or the 90s wait cap passes. Execution then pays only image decode + node build, never the network. FIFO is preserved (later scripts wait behind the held one, their own prefetches already running); a prefetch that fails or passes the cap refuses the script with an explicit error rather than falling back to a main-thread download, and only scripts we start no prefetch for (unknown tool, or no extractable asset URL) keep the old in-build path. |

Material inspections use eight-sample Cycles with denoising on the user's
configured render device. Native asynchronous EEVEE can still block UI drawing
during first-use graphics-context/shader initialization. Automatic final previews
use the scene camera/lighting with denoised Cycles capped at 32 samples; explicit
EEVEE/Cycles requests retain their engine and sample caps. Older backends keep
their prior engine selection. Cycles is a dynamically registered renderer;
the static RNA engine enum must never be used to decide whether it is available.
Its add-on's `scene.cycles` settings signal availability, so it is selected
even when the scene starts in EEVEE; with the add-on disabled the scene keeps
its own engine instead of failing the preview. Solid inspections use
Workbench. Over-budget material inspections fall back to Workbench with an
explicit warning that materials were not evaluated. Over-budget Cycles finals
retain the disclosed EEVEE fallback. Fast and final jobs share the same reservation and cleanup lifecycle.
Collection-instance focus uses one evaluated depsgraph pass and bounded corner
unions, including nested collection offsets/transforms. Source meshes stay
instanced; framing, contact bounds and labels include their visible geometry.

## ScriptExecutor — the second sandbox

Request phases are durably timestamped in the scene dossier by
`common/agent_execution/diagnostics.py`, with monotonic queue, execution and
render durations. Logs omit script/output content. Executor setup/body/cleanup
share one outer lock scope; stdout/stderr restoration has its own finally.
Off-thread reset paths marshal UI/history work to main, and application-exit
cleanup skips Blender data access. See `docs/modules/agent-execution.md`.

**File:** `core/executor.py`. The backend's `validate_bpy_script` is the first line; the plugin's `ScriptExecutor` is the second. Either can reject. Mesh conversion also has a [native-topology preflight](../../../../../docs/modules/agent-mesh-validation.md) before `BMesh.from_mesh`.

`ScriptExecutor.execute(script)`:

1. **AST validation** — `validate_script_ast` in `sandbox_validator.py`. Denylist of forbidden constructs + reflection-escape blocking (matches the backend's S2 hardening) + dangerous attribute checks. Raises `SandboxViolationError` on violation. `_BLOCKED_DUNDER_ATTRS` is the single list used by BOTH this pass and the wrapped `getattr`/`hasattr`/`setattr` in `sandbox_builtins.py`, and it covers the raw slots (`__getattribute__`, `__setattr__`, `__reduce__`, ...) — without those, `object.__getattribute__(cls, '__subclasses__')` walks past the whole denylist, since `object` is an allowed builtin. Format strings are checked too: `'{0.__class__}'.format(x)` resolves attributes in C, so a blocked dunder inside a replacement field is rejected at the literal.
2. **Restricted module wrapping** — `os` and `pathlib` are **not exposed at all** (importing them is rejected — the real modules grant `os.system`/`os.environ`/`Path.write_text`, a full escape); `open` → `restricted_open` (paths gated), `tempfile` → `RESTRICTED_TEMPFILE`, `base64` → `RESTRICTED_BASE64`, `urllib` → `RESTRICTED_URLLIB`, `string` → `RESTRICTED_STRING` (everything but `Formatter`, whose `get_field()` resolves `"0.__class__.__base__"` with the real getattr and returns the object). Pure-Python stdlib (`math`, `re`, `json`, `collections`, `itertools`, `functools`, `statistics`, `heapq`, `bisect`, `copy`, `textwrap`, `fractions`, `decimal`, ...) is pre-injected into `exec_namespace`; `_restricted_import` derives its allowlist from the namespace keys, so injecting a module is all it takes to make `import x` work — and **not** injecting one is how `runpy` (`run_module("os")` returns the real `os` namespace) and `operator` (`attrgetter` takes the attribute name as a string) stay out. Mirrored backend-side in `mixar-backend` `modules/agent/tools/decorator.py:CLIENT_MODULES`.
3. **Safe builtins** — `get_safe_builtins()` returns a curated `__builtins__` dict; no `__import__`, no `eval/exec/compile`, no `vars`/`globals`/`super`/`__build_class__` (so `class` statements are impossible). `type` and the common exception classes ARE exposed — without them a script cannot write `try/except` at all, and the failure only surfaced after a full model round trip.
4. **Handler snapshot** — captures `bpy.app.handlers` lists (`depsgraph_update_post`, `frame_change_post`, `load_pre`/`load_post`, `object_bake_*`, ...). After execution, restores them so scripts can't leak persistent handlers across sessions.
5. **stdout/stderr capture** — `StringIO` redirection. Parses `__RESULT__` prefix lines into `return_value` (the cross-process result protocol — backend's tools rely on this).
6. **Scene-change diffing** — tracks `created_objects`, `modified_objects`, `deleted_objects` by pre/post object set diff. Returned in the response envelope. Both snapshots include every scene, custom properties and authored animation. Binary custom properties use a type/length-qualified SHA-256 of the raw bytes, never their escaped text representation. F-curve coordinates, handles, interpolation/easing enums and amplitude/back/period use bulk RNA reads. Shared action/slot digests are reused only within one snapshot; no cross-call cache may hide an edit. Large payload hashes use `common/utils/digests.py` (bundled cryptography).
7. **`sanitize_value` on return** — recursively coerces non-JSON-safe types (bpy datablocks, IDs, mathutils Vectors) into JSON-serialisable forms.

Result envelope sent over JSON-RPC:

```json
{
  "success": true,
  "output": "<stdout>",
  "created_objects": ["Cube.001"],
  "modified_objects": [],
  "deleted_objects": [],
  "<__RESULT__ dict fields flattened in here>": "..."
}
```

## agent stream → UI: `slot_processor.py` + the C++ editor

When an agent stream event arrives, `_on_event` dispatches to `SlotEventProcessor.apply_event(event_data, scene)`:

1. **Bubble resolve** — `_get_or_create_bubble(bubble_id, scene)` searches `scene.mixie_chat_messages` for a `PropertyGroup` with matching `bubble_id`. Creates one if not found; removes any optimistic-UI placeholder loader.
2. **Per-slot apply**, each in its own try/except so one bad slot never blocks the others:

   | Slot | Maps to |
   |------|---------|
   | `input_type` | `bubble.input_type` (controls which action buttons render) |
   | `loader` | `bubble.loader_visible`, `loader_texts` (JSON-encoded), `loader_rotate_ms`. Starts/stops the animation timer. |
   | `content` | Appended / set / cleared markdown text. Parsed incrementally for C++ rendering (see `markdown_parser`). |
   | `ephemeral` | Temporary FIFO display — last N lines of thinking / streaming text. Cleared on stream complete. |
   | `todo` | `bubble.todo_items` collection (status enum: PENDING / IN_PROGRESS / DONE / FAILED). |
   | `actions` | `bubble.action_items` (buttons: PRIMARY / DEFAULT / DANGER style). |
   | `images` | `bubble.image_items` (gallery with url + alt + caption + thumbnail). |

The C++ editor (`src/source/blender/editors/space_mixie_chat/`) renders `scene.mixie_chat_messages` on each redraw — `mixie_chat_messages_render.cc` walks the collection, `mixie_chat_messages_layout.cc` computes layout, `mixie_chat_slots.cc` dispatches per-slot rendering. Markdown content goes through `mixie_chat_markdown_intern.hh`. Drag-drop of moodboard images is wired in `mixie_chat_dragdrop.cc`.

Persisting chat as scene properties means **chat survives `.blend` save/load** for free. It also means `undo_guard.py` snapshots all scenes' chat collections before every undo/redo.

### Post-response feedback

On a clean stream completion, `queue_processor.py` exposes feedback only on the
newest completed agent bubble. Thumbs up/down share the copy action row and send
ratings 5/1 through the existing `feedback` WebSocket command; 0 remains unrated.
Votes update locally immediately and can switch without waiting for delivery;
the same selected vote is a no-op. Delivery is best-effort on a sequential daemon
worker to preserve click order. Missing sessions and transport failures stay silent.

The compact Comment action opens an optional editor after a vote. Save (or Enter)
submits and closes immediately; Close preserves the draft; Cancel discards it without
posting. Locally submitted comments remain visible and are preserved when switching
votes. The legacy RECEIVED RNA value means locally submitted; no delivery callback
updates RNA, reopens drafts or shows sending/failure status. Native geometry drives
rendering, hover, clicks and QA targets (`chat_feedback_vote`,
`chat_feedback_comment`) in the island, the sole remaining chat surface.

## Session lifecycle

**File:** `core/session.py`. `SessionManager` is a stateless accessor over per-scene properties:

| Property | Type | Purpose |
|----------|------|---------|
| `scene.mixie_chat_state` | enum | `OFFLINE` / `CONNECTING` / `IDLE` / `BUSY` / `MODIFYING` / `AWAITING_INPUT` |
| `scene.mixie_chat_is_busy` | bool | Derived flag for the C++ rendering path (faster than parsing the enum). |
| `scene.mixie_session_id` | UUID v4 | Conversation identifier. |
| `scene.mixie_run_open` / `scene.mixie_run_id` | bool / str | The backend run behind the chat is still open (workers may build while the turn is IDLE). Single writer: `SessionManager.set_run` (main thread); reader `run_open`. SKIP_SAVE. |
| `WindowManager.mixie_instance_id` | UUID v4 | Blender process identifier. |

**Active-scenes registry:** class-level `_active_scenes: set` tracks scene names whose state is `BUSY/MODIFYING/AWAITING_INPUT` **or whose run is open**. Updated only from the main thread under `_active_scenes_lock` (`set_state` and `set_run` both resync). Background threads read it (e.g. `on_script_execute` checks `has_active_session()` to reject stray scripts after a session ends). Counting the run is what lets a background worker's script land while the orchestrator's turn is IDLE — before it, every such script was refused with "Agent session not active".

### Runs that span turns

Backend contract: `mixar-backend/docs/api/frontend/wakeup-turns.md`. Client pins: `tests/test_open_run.py` (run state, typed payloads, composer) and `tests/test_socket_turns.py` (`agent.turn.*`).

- **Run state** — the typed payload `{"type": "run_status", "run_id", "status": "in_progress" | "completed"}` (first payload of every orchestrated turn and again before its final `complete`) is the run's authoritative signal; `queue_processor._handle_typed_payload` feeds `set_run`. `{"type": "cancelled"}` closes the run. `turn_end` closes the run unless a `run_status` arrived during that turn (older backend / chat-only turn). Typed payloads are settled BEFORE the executor's undo-turn bracket; unknown types are still ignored.
- **Lifetime** — a transient WS drop preserves the run (the backend defers wake-ups until the next handshake); a terminal disconnect, `ConnectionManager.disconnect`, `load_pre`, Stop (`abort_session`), New Chat and a history switch close it. `load_pre` also aborts a scene whose turn is IDLE but whose run is open.
- **Wake-up turns and composer** — `turn_events` applies all delivery streams through the same ordered inbox. `composer_send` chooses a native interrupt answer, open-run interjection or initial chat. Each mutation has a stable command ID and each user bubble has its own delivery hint. Joining a run does not end or replace its active stream.

- **Buttons (C++)** — the floating island shows SEND whenever the composer has text and STOP only while busy with an empty composer (`agent_ui_state.cc` `stop_visible`); the generation-cancel branch is unchanged. **Status** — BUSY reads "Running"; IDLE with the run open reads "Working" (`agent_bubble/ui/header.py`, `status_indicator.py`); the cat pulses while the run is open; the viewport lock stays keyed on BUSY/MODIFYING; the parked auto-resume and the orphaned-turn check skip scenes with an open run.

**Session start (`start_session(scene, user_request)`):** generates a new `session_id` only if none exists; otherwise continues. Sets state to `BUSY`. Returns the session_id.

## Chat history archive

**Files:** `core/chat_history.py` (store), `core/chat_serializer.py` (generic PropertyGroup↔dict snapshot/restore, shared with `export_ops.py`), `ui/operators/history_ops.py` (data + operators), and the **C++-drawn overlay** split across `editors/space_mixie_chat/mixie_chat_history_overlay.cc` (layout + drawing), `mixie_chat_history_events.cc` (clicks/keys/scroll/cursor), `mixie_chat_history_util.cc` (RNA readers + text/glyph helpers) and `mixie_chat_history_intern.hh` (shared constants/colors).

The list UI is a custom screen-space overlay in the chat main region (drawn after `mixie_chat_draw_messages`, like the scroll indicator — so it also appears inside the floating agent bubble): dim scrim + rounded card, "Chats" header with count and a close ✕, an always-focused **search field** (every printable key filters titles case-insensitively; Backspace edits), **date-group section headers** ("Today" / "Yesterday" / "Previous 7 Days" / ...), hover-highlighted rows (accent dot on the open chat, dimmed relative time, delete ✕), **pixel-smooth scrolling** (wheel/trackpad write `history_scroll_target`; the draw eases `history_scroll_px` toward it on the shared anim pump, rows scissor-clipped to the list viewport, slim thumb), **keyboard navigation** (Up/Down move an accent-outlined selection auto-scrolled into view, Enter opens the selection — or the first match while searching — Delete arms/confirms delete, Page Up/Down scroll a page), ESC (disarm → clear search → close) / click-away to close, open fade+slide animation. Contract with Python:

- `WindowManager.mixie_chat_history_visible` (bool) — toggled by `MIXIE_CHAT_OT_show_history` (header history button, which syncs first); the C++ side clears it on ESC / click-away / close ✕ / row open.
- `WindowManager.mixie_chat_history_entries` — runtime mirror of the store (title in `name`, `session_id`, precomputed short `when` label + `group` date-bucket label; a section header is drawn whenever `group` changes between consecutive newest-first rows), rebuilt by `sync_history_entries()` on open and after deletes; C++ only reads it (via RNA, same pattern as `scene.mixie_chat_messages`).
- Row/✕ clicks dispatch `mixie_chat.open_history_session` / `mixie_chat.delete_history_session` with a `session_id` string prop (`WM_operator_name_call_ptr`, same as slot-action clicks; delete is arm-to-confirm in the overlay: first ✕ click (or Delete key) arms the row — red "Delete?" — the second dispatches ExecDefault; any other click or ESC disarms (no OS popup, which anchored its OK button under the clicked ✕)). Overlay state (scroll, search query, keyboard selection, hover/hit rects, panel bounds) lives per surface in `MixieChatRuntime` (`history_*` fields); events are handled first in `mixie_chat_ui_handler` (all keyboard input is consumed while open — the search field owns it), hover in the region cursor callback (`art->event_cursor` is set on the chat/bubble main regions so it fires per mouse-move) — both modal while open.

"New Chat" (`MIXIE_CHAT_OT_new_session`) tries to archive the conversation before clearing `scene.mixie_chat_messages`. History lives outside the project. Ordinary .blend and .mixar saves include each scene's live chat. To share a copy without those messages, use File → Export → Mixar Chat: Export .blend without chat history.

```
~/.mixar/chat_history/<session_id>.json   full transcript (serializer dicts) + metadata
~/.mixar/chat_history/index.json          metadata index (self-heals by rescanning)
~/.mixar/chat_media/<session_id>/         copies of referenced local images
```

Key mechanics:

- **Write failures** — `archive_current(scene)` returns `False` for a skipped save and raises if writing the transcript or its index entry fails. New Chat, switching chats, closing tabs, sign-out and turn completion warn and continue. The user dismisses the toast because another tab can save an older copy of the same chat. Without a 3D viewport, Blender shows a popup.
- **Upsert by session_id** — `archive_current(scene)` also runs at every turn end (`queue_processor._handle_agent_complete_internal`, IDLE branch), so history is crash-safe. `created_at` is preserved across upserts; oldest sessions beyond `MAX_ARCHIVED_SESSIONS` are pruned (records + media).
- **Sanitize on archive** — mirrors abort semantics on the snapshot dicts: loader-only bubbles dropped, `*Stopped*` marker on interrupted content, stale `action_items`/`input_type` stripped, RUNNING steps settled, live thinking collapsed.
- **Media copy** — chat images/screenshots live in Blender's per-session temp dir and die on restart; archive copies referenced local files into `chat_media/` and rewrites paths (capped by `CHAT_HISTORY_MEDIA_MAX_BYTES`; http(s) URLs untouched).
- **Reopen** (`MIXIE_CHAT_OT_open_history_session`) — tears down any in-flight turn (same cleanup as New Chat), archives the outgoing chat, restores the transcript via `restore_propgroup`, and sets `scene.mixie_session_id` back. The **backend resumes the conversation from its LangGraph checkpoint** keyed by that id (`thread_id == session_id`) — the transcript itself is never uploaded. Checkpoints are retained `CHECKPOINT_RETENTION_DAYS` (7) server-side; after expiry a reopened chat still shows its transcript but the agent starts contextually fresh.
- **Refused session** — `core/refused_chat.py` skips a transcript already in this account's History. Otherwise it uses a fresh ID. If the write fails, the chat stays open under that ID so later saves cannot overwrite the original.
- **Account scoping** — records store `user_email` (`scene.mixie_chat_user_id`); the popover filters to the logged-in account, and the backend independently enforces checkpoint ownership on resume.

## Undo guard

**File:** `core/undo_guard.py`. Blender's undo system rolls back scene properties — including `mixie_chat_messages`. Without intervention, every undo erases chat. The guard installs four `@persistent` handlers:

- `undo_pre` / `redo_pre` → `_snapshot_all_scenes()` deep-copies every scene's chat collection.
- `undo_post` / `redo_post` → `_finish_walk()` clears the saved snapshots before applying them. If `mixar_last_undo_restored` is false, it skips transcript writes, run repair and the all-tabs warning. A committed preload counts as a restore.
- Compare the restored messages with the captured transcript before writing. Rebuilding an equal collection materializes unset defaults and changes the serialized Scene property layout on the next press.

Snapshot covers everything: `sender`, `text`, `bubble_id`, all loader fields, content/ephemeral, attachments, todo_items, action_items, image_items.

## Render guard (depsgraph segfault defense)

**Location:** `main_thread_executor.py`. Blender hard-crashes (segfault) when a script mutates scene/depsgraph state on the main thread *while* a render is actively writing frames — the render thread holds depsgraph state that concurrent mutations corrupt. Observed in production with a render_animation call followed by an orchestrator-emitted scene-edit script.

**Two independent signals**, checked together:

1. `bpy.app.is_job_running('RENDER')` — Blender's own job tracker (since 2.93). Canonical.
2. Handler-driven `_rendering_now` flag — set by `render_init`, cleared by `render_complete`/`render_cancel`. Belt-and-suspenders for the brief window in some Blender builds between `render_init` and the job appearing in the WM job list.

Either says "rendering" → defer-and-retick: leave the script on the queue, return `TIMER_INTERVAL`, re-check next tick. The post-dequeue path re-checks too (narrow race between peek and dequeue).

## File-load lifecycle

**File:** `core/file_handlers.py`. When the user opens a new `.blend`:

- `load_pre` — flush all agent stream handlers (`cleanup_all_turn_handlers`), stop the main-thread executor (`cleanup`), clear pending responses, force-OFFLINE all scenes and close their runs (a scene whose turn is IDLE but whose run is open is aborted too). **K6 fix** wraps each step in `try/except` so a partial failure (a stale agent stream handler that refuses to close, etc.) doesn't strand later cleanup steps.
- `load_post` — re-init session state for the newly-loaded scenes (chat messages persisted as scene properties are still there).

## Cross-channel contracts (the invariants)

These are the contracts between the two repos. Breaking any of them on either side causes a class of failures:

- **`__RESULT__` protocol** — all `bpy` scripts that need to return data MUST `print("__RESULT__" + json.dumps(result))`. Plugin executor captures stdout and parses lines beginning with this prefix. Bare expressions at the end of the script are discarded.
- **`mixie_session_id` per scene** — backend addresses scripts to a specific session; plugin routes execution to the matching scene by this property. The non-pinned `agent:<connection>`/empty session runs against the user's active scene; any other unresolved per-scene session is **rejected** (see "Per-scene hard-fail" above), never silently misrouted.
- **Slot event shape** — `loader` / `content` / `ephemeral` / `todo` / `actions` / `images` / `input_type` / `interrupt_context`. Choice contexts may set `include_cancel=false` when their explicit actions are exhaustive (export preflight uses exactly Fix and Export, Export Anyways, Stop). `file_save` context is restricted to format, scope, extension, and sanitized suggested filename. Preflight reports and decisions never carry a path; the chosen path is held only in `core/export_destination.py` and never enters an agent stream or HTTP payload.
- **Tool-call pairing invariant** — every `tool_use` the backend emits must get a matching `tool_result`. B5 (RPC timeout), B6 (disconnect buffer), B8 (queue full), B-Mira (invariant guard), B1 (compaction scrub) all defend this from a different angle.
- **JWT shared across both channels** — same token, refreshed in lock-step via `refresh_access_token_shared` (K5).
- **Generation callbacks (`generation.agent_result`)** — the client owns generation submission, download and import, so it reports terminal outcomes through an acknowledged JSON-RPC request using the same method and params as the notification API. `common/job_queue/core/agent_results.py` retains callback params independently of the visible queue until the backend returns `received: true` (a `relay_failed` result retries), permanently refuses the request, or the 20-attempt/one-hour retention budget expires. Give-up logs once and prevents reinsertion without marking the result acknowledged. Queue acceptance alone never sets `Job._agent_reported`. Timed retries and the post-handshake sweep preserve the generation identity, which the backend deduplicates. The retry timer survives file loads; socket response callbacks only enqueue Python data for the main-thread sweep. This is process-local recovery, not persistence across app restarts. Retopology claims the WindowManager ref once for its per-mesh fan-out: all accepted siblings share it, and one combined outcome waits for all of them to finish. Outside that scoped batch, the enqueue script's WindowManager ref is consumed even on duplicate rejection, and the shared GUI/headless execution pump clears any unclaimed ref at the script boundary. Frozen params: `agent_ref`, `generation_id`, `feature_key`, `job_type`, `model`, `label`, `backend_job_id`, `status`, `error`, `result_names`; local paths are excluded.
- **`request_id` uniqueness** — within a connection lifetime. Plugin's `_pending_responses` and backend's tool-call tracking both key on it.

## Agent export lane (`core/agent_export.py`, `core/export_package.py`, `core/export_verify.py`)

Two backend tools, both bound by `load_tools("export")`; the contract is the backend's `modules/agent/tools/domains/export.py`. The backend never receives a local path — every reply carries basenames and folder KINDS, and error strings are scrubbed of path-like words on the client.

- **`export_scene`** → `core/agent_export.py`: `inspect_export(spec)` (readiness preflight, `core/export_preflight.py`; a named/selected Empty, root or collection instance expands to its mesh DESCENDANTS, and the resolved `mesh_names` are carried — in the report, in `spec["mesh_names"]` when the backend echoes them, else remembered client-side per `(scope, object_names)` — so repair and export never re-read a selection an operator has since changed) → optional `repair_export(...)` → `run_export(session_id, spec)` (pops the picker path parked by `mixie_chat.choose_export_location` in `core/export_destination.py`) or `run_export_to(session_id, spec, folder_kind)` (picker-less: `downloads` / `library` / `temp`, `_unique_path` never overwrites), or `run_export_to_remembered(session_id, request_id, spec)` — the picker also remembers `dirname(filepath)` per session under the backend's `request_id` — carried in the file_save `interrupt_context`, stored on the bubble as `export_request_id` by `slot_processor._apply_interrupt_context_slot`, handed to the picker by the slot action; the bubble id is the fallback for a backend that sends none (15-minute expiry, overwritten by the next pick, cleared with `clear_all_destinations`), so a retried `export_scene` in the same request writes `<suggested_filename><ext>` there (`folder: "chosen earlier"`, `remembered: true`) instead of opening a second picker; no memory → `{success: false, remembered: false}` with no error text. `run_preflight` resolves targets in the same order as export (backend `mesh_names` → client memory → fresh), so a resumed tool call after the picker never re-reads a changed selection. The native exporter runs under the `use_case` preset table (`core/export_presets.py` — `PRESETS[use_case][fbx|gltf|usd]` over `COMMON`; unknown use cases fall back to `other`) and the `animations` clip request (`core/export_clips.py`: `None` = all, `[]` = none, names = only those Action/NLA-strip names, matched case-sensitive then case-insensitive; non-matching NLA tracks AND strips are muted, matching ones are force-UNMUTED (workflows leave every clip muted and the FBX exporter skips a muted track), a matching active action is pushed onto a temporary track, everything restored in `finally`; glTF uses `export_animation_mode='ACTIONS'` for a selection because its NLA_TRACKS mode writes every track whatever its mute flag; USD has no per-clip selection and says so in `warning`). The result carries `clips` / `clips_requested` / `clips_missing`, the applied `preset`, a `verification` dict and `duration_ms`.
- **`export_asset`** → `core/export_package.py::export_package(...)` (moved from the h3d branch's `uv_bake`; manifest `generator` is `"Mixar export_package"`, the old tag is still recognised when clearing a previous package): world-baked copies (a named empty stands for its mesh and armature descendants; a SKINNED mesh's copy keeps its vertex groups, transform, armature parent and Armature modifier with every other modifier applied, is never joined, and so stays a skin in the file) + `textures/` + `manifest.json` + optional texture tiers / `.blend` source / README into a NAMED destination (`mixar_exports|downloads|documents|desktop|project`). Returns the h3d shape plus `verification` (and `glb_check` = the same dict for GLB) and `animations` (clips / requested / missing / mode / warning; `clips` are the ones the FILE holds). glTF exports set `export_anim_single_armature=False`, so a file holds only the armatures' active action and NLA strips, never every bone action in the .blend. Verification counts `skins` and `skinned_meshes` (a mesh node naming a skin whose primitives carry JOINTS_0 + WEIGHTS_0): fewer than the meshes the glTF exporter writes as skins is an issue (`export_verify.writes_gltf_skin`, the exporter's own rule: an Armature modifier naming an armature, weighted vertices, not bone-parented to that armature — a bone-parented prop is a plain node, no skin), as is a clip nobody requested (`tests/qa/skinned_export_blender_smoke.py` proves both against the real exporter). Materials no exporter reads (procedural nodes in front of a Principled input, a non-Principled surface, an unbaked paint stack) are baked to images on the COPIES first in an ENGINE package only (`engine=` set; `core/export_bake.py::baked_procedural_materials`; an ordinary export_asset bakes nothing and has no `baked_materials`): each such material's faces, across every copy using it, are smart-projected into a `MixarBake` UV layer (copied from the render map, so other faces keep their UVs; it then replaces that map under its name), every linked channel is baked with Cycles (EMIT through a temporary emission for a Principled input, DIFFUSE colour / ROUGHNESS for other surfaces, tangent NORMAL), at 128 px per metre of the material's area in [256, 2048], and the copies get a Principled/image material. Faces of other materials render into a 1x1 sink; the render engine and bake settings are restored, the user's materials are untouched, and a 240 s budget skips the rest. Baked textures are kept between exports (`core/export_bake_cache.py`, `<Mixar data>/bake_cache/<key>/`, pruned past 2 GB): the key is the material's node tree, the bake plan and size, and the world geometry of the faces it covers, so an unchanged material is reused first at no budget cost and an export the budget cut short continues on the next one (`tests/qa/bake_cache_blender_smoke.py`: reused textures are byte-identical to a fresh bake; an edited material bakes again). The result's `baked_materials` lists baked (material, objects, channels, px, reused) and skipped (material, reason, which says to export again), and the result's `warning` names the materials that went out unbaked; a bake failure exports the originals unbaked.
  - `engine=` (`godot` glb/gltf/fbx | `unreal` / `uefn` fbx; `core/engine_targets.py`) makes it a game-engine package: each copy carries its original's validated `mixar_*` game tags (role, body, pivot, nav, light, collision; glTF node extras via `export_extras`), gets a collision mesh named for the importer (Godot `<mesh>_col-convcolonly` / `-colonly` parented to the copy; Unreal `UCX_<mesh>_00` siblings, a `mesh` shape is `complex_as_simple` with no extra mesh; skinned meshes default to none), an Unreal-family FBX takes the `unreal` preset, and `manifest.json` + the return carry `engine` = `{target, version, axes: "blender_z_up", objects, collision_nodes, issues}`. Verification expects `mesh_count + extra_meshes` (the hulls). Hulls live in the temp collection, so `_cleanup` removes them.

## Game-engine link (`core/engine_link.py`)

The desktop end of the agent's `engine_*` tools (backend `tools/domains/engine.py`, `docs/agent/game-engine-link.md`). A Mixar Link add-on in the user's engine (Godot 4.5+, repo `mixar-engine-godot`) runs an MCP server on 127.0.0.1 and writes `~/.mixar/engine-link/<engine>-<pid>.json` (port, bearer token, owner-only). `adapters()` lists the live ones newest first (a file whose port no longer answers is skipped). `McpClient` speaks Streamable HTTP (`initialize` → `Mcp-Session-Id`, one re-initialize on a 404). The backend calls `link_status()`, `link_call(tool, arguments)` (`CALLABLE_TOOLS` only) and `link_import(folder, destination)`. The import resolves an `export_asset` package by destination kind + folder name (`export_package.destination(..., create=False)`) and hands the absolute folder to the engine only, so `import_package` is never callable by name. Results are `{success, data, error?, image_base64?, image_mime?}`, with absolute paths scrubbed. Calls never hold the main thread: `core/engine_prefetch.py` starts each engine call on a worker thread as its script arrives (one call at a time), and the script takes the stored answer.
- **Capability**: the client sends `engine_link_v1` in the handshake (not from a sandbox role). The composer's engine chip (`core/engine_connect.py`, `ui/properties/engine_chip_props.py`) has an empty name — the C++ draws no chip — and its pump, refresh and Connect operators do nothing until a handshake reply lists `engine_link_v1` in `server_capabilities`; only a reply changes that, so an offline socket keeps the last answer.
- **Project assets** (`core/engine_assets.py`): `link_call` answers two calls itself, so the agent finds and places content the user brought into the engine project (Fab, Marketplace, Quixel Megaplants) instead of asking for a path. `assets` (`{query, folder, kind, limit}`; every query word in the path, most words in the name first; `groups` per folder and the folder's `folders`): Unreal through Epic's EditorToolset in the same MCP server (`AssetTools.find_assets`, one typed search per kind — a Megaplant tree is a SkeletalMesh — `list_folders`, `get_asset_class` for `kind="any"`; Unreal's schema makes every string argument required), Godot through Mixar Link's `list_files` (the root goes as `res:///`: Mixar Link 0.4.0 trims one trailing `/` before its `res://` check). `place` of an Unreal path outside `/Game/Mixar` (Mixar packages stay Mixar Link's): Epic's `SceneTools.add_to_scene_from_asset` with Blender's frame converted (m → cm, Y and yaw flipped), a unique label, refused while the game plays or in an unsaved `/Temp/` level, then saved by Mixar Link's `save_scene`, or — in a plugin-mode user level, where it refuses — by Epic's `AssetTools.save_assets` of that level's package alone (`asset_paths=[level]`; Epic's `save_actor` cannot write a new external actor, and the empty list — Unreal's save of every dirty package — is never sent). That fallback never writes the user's own edits: Epic's `AssetTools.is_dirty` is read on the level before the spawn, and the level is saved only when it was clean then and the place dirtied it; a level that already had unsaved changes, an unreadable dirty flag, or an Open World level (actors in their own packages under `__ExternalActors__`, found with `list_folders`) is placed with `saved: false` and a note to save with Ctrl+S. The backend gives `place` a 180 s budget, which the desktop's per-call budgets take as `timeout`. A call that times out from the spawn on (`add_to_scene_from_asset`, the save after it, Mixar Link's own `place` for Mixar packages and Godot) answers `engine_link.PLACE_TIMED_OUT` — the backend's wording: the placement may have completed, check `engine_scene_tree` before placing again — so the agent never places a second copy; a timeout before the spawn stays a plain failure. `LinkError.timed_out` tells a timeout by its type (`TimeoutError`, or a `URLError` whose `reason` is one), never by its text, and a timed-out handshake is never one. A `status` that lists its tools (Unreal) gets `assets` added; one that lists none (Godot) stays without a list, so every call reads as available; `scale` / `snap_to_ground` never reach Mixar Link's own `place`.
- **Editor toolsets (Unreal, Godot), passed through** (`core/engine_mcp.py`, capability `engine_mcp_v1`, not from a sandbox role): Unreal 5.8's editor MCP server has three top-level tools — `list_toolsets`, `describe_toolset`, `call_tool` — through which every Epic toolset (assets, scene, materials, Sequencer, PCG, UMG, `ToolsetRegistry.AgentSkillToolset`, …) is reached by progressive disclosure, as Claude Code uses them. The backend's `engine_list_toolsets` / `engine_describe_toolset` / `engine_call_tool` call `link_mcp_list_toolsets()`, `link_mcp_describe(toolset_name, tools=None)` and `link_mcp_call(tool_name, toolset_name="", arguments=None, timeout=60)`, which call the server's own tools through the BASE `McpClient.call` (never `UnrealMcpClient.call`, which wraps into Mixar Link's toolset) and answer `{success, data, error?, images?}`: list → `{toolsets: <server text>, instructions?}`; describe → the toolset JSON, filtered to `tools` (short or full names, whichever way the server names them; unknown ones in `missing`), or — unfiltered and over 40,000 characters (Sequencer, Blueprint) — compact (name + first description line, `truncated`, a note to pass `tools=[…]`); call → `{result: <returnValue, else the JSON or text>, truncated?, total?}`, cut to ~60,000 JSON characters (lists keep their first items, `total` maps each cut list's path to its length; strings keep their start). No allow- or denylist, it never saves on its own (the agent saves explicitly), and in Unreal Mixar Link's plugin mode does not apply — it guards only Mixar's own wrappers. Arguments pass verbatim; every string back is scrubbed (keys and errors too). Images come back inline as `images: [{data, mime}]` (first three): MCP image items, and any `{mimeType: "image/…", data}` object in the answer (Epic's CaptureViewport / CaptureAssetImage put the PNG there), which the result keeps as `{mimeType, attached}` so no base64 reaches the text. Godot: Mixar Link 0.5.0+ serves the same three top-level tools on its own server (toolsets `godot.classes`, `godot.scene`, `godot.resources`, `godot.files`, `godot.editor`, built on Godot's reflection), reached through the same base client; `_client` asks the add-on's `status` once per client and, without `toolsets: true`, refuses all three with `GODOT_UPDATE` (update the Mixar Link add-on). Dotted names split at the last dot (`godot.scene.set_properties` → toolset `godot.scene`, tool `set_properties`). The add-on itself keeps writes under `res://mixar/`, plugin mode's editable scenes and the run-script gate (`godot.editor.run_script` runs only with `approved_by_user`, which only the backend sets after the user approves); the client passes arguments verbatim. Error and time-out texts are engine-neutral. A timed-out call says it may have completed. The scripts import from `engine_mcp`; `engine_prefetch.PREFETCHABLE` maps each function to its module (a script naming another module is not prefetched), so these calls also run on the worker thread one at a time (budgets: list/describe 30 s, call its `timeout`). `link_status` sets `editor_toolsets`: true for an Unreal adapter and for a Godot add-on whose status says `toolsets: true`, false otherwise.
- **Connect engine sheet** (`ui/operators/engine_ops.py` + `engine_sheet_ui.py`, state in `ui/properties/engine_dialog_props.py`): the engine card's footer opens the shared sheet (`common/sheet/kit`, as AI Provider settings and Connect MCP) — an ENGINES sidebar whose rows lead with the engines' real logos (`core/engine_logos.py`: `assets/engines/{godot,unreal}.png` loaded once into a previews collection when the sheet opens, passed as `kit.choice(icon_value=…)`, drawn by the PROVIDER_ROW painter from the full preview; licences in NOTICE.md / REUSE.toml) and a CONNECTED list of the live editors; a PROJECT caption with New / Existing chips; quiet field labels over a name and a location (a Browse pill docked in the field runs `mixar.engine_browse_folder`; the location is remembered in the per-user config as `engine_projects_dir`, default `~/Documents/Mixar Games`) or the existing project's folder; the check line (or what must be installed first); one line on what Connect changes (closing Unreal first only for an existing project); and the engine's status beside Connect (`kit.confirm`: closes the sheet and runs `mixar.engine_connect_start`; the chip shows the progress). The right column never repeats the engine the sidebar names. `core/engine_projects.py` checks the folder: a new project goes only into a missing or empty folder, or one already holding that engine's project (Connect reopens it); another engine's project or any other files refuse Connect with the reason, and the sheet suggests the next free name on open. `engine_connect.connect` repeats the check, so a Godot and an Unreal game never share a folder whatever calls it.
- **Verification** (`core/export_verify.py::verify_export(path, fmt, expected)`, contract §5) runs after the write while the client still knows the path and never raises (`checked: false` + reason in `issues`). GLB/glTF parse the JSON (WORLD-space bounds: `core/export_gltf_bounds.py` composes node matrices/TRS down `scenes[0]` and unions the transformed POSITION boxes; more than one `scenes` entry is an issue — the glTF exporter walks every Blender scene unless `use_active_scene=True`, which every Mixar glTF call site now sets: presets, `common/job_queue/core/model_io.py`, `connector/core/unreal_export.py`); OBJ is text-scanned with `.mtl`/texture existence; FBX / USD / USDC / USDZ are header-checked then re-imported by `core/export_reimport.py` into a temporary collection of the ACTIVE scene (a `temp_override` onto a new scene makes the FBX importer fail on pose bones — `KeyError: 'Bone'`); 250 MB cap, every imported datablock and the collection removed, selection/active/mode restored — USDZ additionally lists the zip. FBX re-imports name clips `<armature>|<stack>|<clip>`; `file_clip_names` maps them back to the scene names for `clips`. OBJ: Blender writes `map_Kd` only for on-disk images, so `core/export_obj_textures.py` stages every used image into `<stem>_textures/` beside the OBJ (unique-named) and exports with `path_mode='RELATIVE'` — packed bytes are written verbatim with the image's real extension (Blender has no DDS writer and `file_format` has no `DDS` member; an undecodable image with `size == (0, 0)` still ships), on-disk files are copied, only generated images are rendered to PNG; the emptiness floor is 64 bytes for OBJ/glTF, 512 for binaries.
- **Telemetry**: `export.initiated` (`via: "agent"`, `tool`) and `export.completed` from both tools through `common/analytics/export_events.py` — counts, kinds, verification flags and `duration_ms` only, never a path, object name or file name.

## Where to look for what

| Question | First file to read |
|----------|---------------------|
| Why did a tool call hang forever? | `main_thread_executor.py` (queue, render guard, B3/B6) |
| Why is the bubble showing stale content? | `slot_processor.py` (slot apply) + `markdown_parser.py` |
| Why did Blender just segfault? | render guard in `main_thread_executor.py`, or sandbox bypass in `executor.py` |
| Why did the agent stop responding mid-turn? | `turn_events.py` / `socket_connection.py` (replay availability, connection state) |
| Why am I getting auth errors on long sessions? | `jsonrpc_auth.py` K5 shared refresh; check both channels hold the same token |
| Why did the chat disappear after undo? | `undo_guard.py` snapshot keys, `_finish_walk()` and `_restore_all_scenes()` |
| Why did loading a new `.blend` break the agent? | `file_handlers.py` load_pre cleanup + K6 exception-safety |
| Why is the plugin using 15% CPU at idle? | `animation_manager.py` + `queue_processor.py` K2 scene iteration |
| Why didn't my script run? | First check sandbox in `executor.py` + `sandbox_validator.py`; then check session state in `session.py`; then check the render guard. |
| Why is the '@' mention dropdown missing/stale/mis-clicking? | `core/mention_registry.py` (candidates + ranking) and `ui/properties/mention_props.py` (query callback); interaction/geometry live C++-side in `editors/space_mixie_chat/mixie_chat_mention.cc` + the textedit hooks in `editors/interface/interface_handlers.cc` |

## Companion docs

- Backend-side companion (graph, agents, middleware, transport): `modules/agent/ARCHITECTURE.md` in the private `mixar-backend` repository.
- Fix rationale for the May 2026 audit and the deferred items / verified false positives: `docs/reviews/AGENT_STUCK_INVESTIGATION.md` and `docs/reviews/AGENT_REVIEW_2026_05_BACKLOG.md` in the private `mixar-backend` repository.

## Turn checkpoints (`core/turn_checkpoints.py`, `ui/operators/checkpoint_ops.py`)

Modules: `core/turn_checkpoints.py` (policy: capture, the jump, caps, the
public names), `core/checkpoint_store.py` (paths, index, per-kind prune),
`core/checkpoint_timeline.py` (position math, undo stamp, document helpers),
`core/checkpoint_backend.py` (bookmarks and rewinds on a worker thread),
`core/checkpoint_budget.py` (retiring session directories);
`ui/properties/history_props.py` (the card's WindowManager mirror) and
`ui/operators/checkpoint_ops.py` (card sync, the revert operator).

For a fresh turn `chat_ops.send_message` attempts to capture the document before
inserting the user bubble. The native disk writer captures bytes without
a thumbnail. Turn, tip and safety captures run save_pre before serialization
and save_post after capture and restoration of temporary state. File readers
must use the published index because the callback path is logical. Automatic
resource packing preserves the last recovery paint. The
bubble windows and their layouts are temporarily unlinked and restored.
Only binaries missing the snapshot API use `save_as_mainfile(copy=True,
thumbnail=False)` inside `keep_windows_for_snapshot`.

`core/checkpoint_admission.py` owns one queued fresh turn. While a writer or
the byte budget prevents capture, the timer retains detached text, encoded
media, names, project and Sketch context, history and mode settings.
Folder and file selections exclude chips added later or removed before dispatch. It resolves
the original scene UID and session even when no window shows that tab, removes
the transient bubble before capture, then calls the shared composer dispatch
once. A final retry at 1.5 seconds ignores the readiness hint. Another Send
brings that retry forward to preserve order. If capture fails, the writer stays
busy or the timer cannot run, the original message goes out without a checkpoint.
Closing the conversation or loading another document cancels visibly.
Only successful dispatch releases a provisional receipt for publication.
Refusal preserves the draft and timeline. Direct RNA edits can bypass undo and
graph notifications, so an earlier capture can never substitute for this one.
`bind_request` accepts a pending receipt. The FIFO publishes the compressed
file and then its index under `~/.mixar/checkpoints/<session>/`, deduplicating
by SHA-256 and keeping the newest 20 turns per session. No pending file
is listed. The entire document is replaced by a jump, so pending turns in
any tab lock jumps until publication or failure. A file load preserves the
old timeline write while invalidating its journal update. A clean quit
drains pending writes. A crash keeps the last published index. After dispatch,
a missing capture or failed publication warns that the turn cannot be reverted.
Tip and safety copies must finish before a destructive read.

**One timeline, position = chat length.** The snapshot before turn N holds N-1
user messages, so `timeline(session_id, scene)` splits the turns by the scene's
user-message count: turns at or below it are *applied*, above it *reverted*.
Nothing is stored to know where the scene is, so a restart or a reopened file
cannot disagree with the card. Reverting turn N (`restore`) reads the "before
turn N" snapshot and takes every later turn with it; reapplying a reverted turn
N reads the state after N, which is the "before turn N+1" snapshot or, for the
last turn, the `tip` record. A row therefore alternates between the two lists
and never mints a copy of a stored state. Only what a jump would lose is
captured first (`_keep_leaving_state`): the `tip` when leaving the end of the
line (replaced when the tip changed), and hand edits made on a reverted
position as a `safety` record ("your edits after turn K", own cap
`MAX_SAFETY_PER_SESSION`). "Changed since the jump" is answered by Blender's
undo stack: the native `mixie_chat.undo_stamp` operator writes a fingerprint
(step count, active step) to `WindowManager.mixie_chat_undo_stamp`, taken right
after each read (`_note_arrival`) and compared on the next jump. A file read
resets the stack; interactive operators, UI property edits and scripts that
push a step move it; the chat's own property writes and the re-title do not.
Limits, accepted: a script writing `bpy.data` directly on a reverted position
is invisible (its edits are lost on the next jump), and a UI edit of a
scene-owned chat property counts as a change (one spare snapshot, within the
caps). Depsgraph traffic and file hashes are never consulted: a layout change
(the island expanding, an area changing type) flushes every ID, and a re-saved
.blend is never byte-identical. Turn numbers are the user-message count at
capture plus one, so a reply or interjection that adds a user bubble without
a snapshot leaves a gap; `_state_after` uses the next stored turn and the
prompts name stored turns only. A message sent from a reverted position drops
the reverted turns, the tip and any safety copy from that dead line (`capture`
with `kind="turn"`); a replaced line is not kept, by decision. Reverting to
before turn 1 predates the backend conversation (`session_was_new`, or a
rewind answered `has_conversation: false`): the chat's session id is cleared
for the next message, and `Scene.mixie_checkpoint_session_id` remembers the
directory so the card (`checkpoint_session_id`) still lists the timeline and
the turns can be reapplied; a new message from there mints a new session and
forgets it. A jump whose keep-capture fails is refused ("nothing was
changed"); a jump whose read fails drops the record it had just captured.
Every read is preceded by the Agent Bubble purge
(`close_restored_agent_bubble_windows`): snapshot saves keep the island open,
so the restore is the one place that closes it before a file read.

**Card.** The header (and the island's history-button row) shows a
Checkpoints button once the session has one. It opens the native past-chats
card in CHECKPOINTS mode (`checkpoint_ops.sync_checkpoint_entries` fills
`WindowManager.mixie_chat_history_entries`, sets `mixie_chat_history_mode`,
and passes the `can_restore` lock and its reason as
`mixie_chat_history_locked` / `mixie_chat_history_notice`): no search, the
sections "Turns" (applied, newest first), "Reverted turns" and "Safety
copies", rows read "Turn N · label" / "Safety copy · your edits after turn K",
a footer explaining the model, dimmed rows and no hand cursor while locked. A
row arms on the first click and acts on the second; the armed prompt is
computed per row by Python (`checkpoint_row_action` → entry `action`):
"Revert this turn?", "Revert turns 3–5?", "Reapply this turn?", "Reapply
turns 2–4?", "Bring back?". No modal dialog: the second click is the
confirmation, and the operator runs in EXEC only. QA targets: `chat_checkpoint_row`
(`value` = checkpoint id, `sel` = armed, `detail` = section name) and
`chat_checkpoints_close`; the chats mode exports `chat_history_row` /
`chat_history_close` the same way.

**Restore mechanics.** Only while the session is IDLE with no open run. The
snapshot is read with `wm.recover_auto_save`, then the native
`mixie_chat.retitle_document` operator gives the document its recorded
original path back in memory and marks it modified. Restore never writes the
artist's project: a titled project is dirty on its own path until they save,
an untitled one stays untitled so Ctrl-S opens Save As. Snapshots retain the project path in the recovery header and do not
remap relative references to the checkpoint folder. Recovery must return `FINISHED`: a cancelled read reports
failure without saving the document or rewinding the backend conversation.
`load_pre` skips its session abort while `turn_checkpoints.is_restoring()`,
and `turn_events.drop_scene` fences the session so the reconnect-time recovery
check does not replay the undone turns into the restored chat (the next send
lifts the fence). The checkpoint is bound to the turn through
`TurnTransport.last_command_id`, not the user bubble's `bubble_id` (a
collection reference taken before the placeholder bubble is added can go
stale). The backend is told on a worker thread — `checkpoint.mark` for a new
tip or safety record, then `checkpoint.rewind` to the record the scene landed
on — and `composer_send.can_send` refuses while that is in flight. On the 5.2
Zen layout the chat is the native island; its C++ card header draws a third
disc (arrow glyph, `AGENT_HDR_BTN3_CX`, `space_agent_bubble.cc`) that runs
`mixie_chat.show_checkpoints`. The operator defers the jump to a timer when it
is invoked from that temporary window, and the file read (and any keep
capture) runs under a `temp_override` of the main window. Contract: mixar-backend
`docs/api/frontend/turn-checkpoints.md`.
