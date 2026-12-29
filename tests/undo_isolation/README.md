<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Per-tab undo: isolation lab (design M0)

`undo_isolation_lab.py` (the entry point; the machinery is `undo_lab_core.py`, the probe
sets `undo_lab_probes.py` for M0/M2/M3/M4 and `undo_lab_m5.py` for M5 with the review probes
P17–P24) runs INSIDE a built Mixar bundle, headless:

```bash
MIXAR_UNDO_LAB_EXPECT=document build/Dev/bin/Mixar.app/Contents/MacOS/Mixar \
  --background --factory-startup --python tests/undo_isolation/undo_isolation_lab.py
```

It builds three scene tabs with disjoint datablocks (C manual, A and B agent-like with
bracketed turns), interleaves their steps on the one undo stack, then undoes / redoes with
the window on C and fingerprints every tab before and after each press. `report.json` lands
in `MIXAR_UNDO_LAB_OUT` (default `/tmp/mixar-undo-lab`); one `M0 <probe> / <check>: PASS|FAIL`
line per expectation.

Two contracts: `document` (what a document-wide undo does: the press reverts A's newest
turn and moves the window) and `isolation` (the per-tab design: only C moves, the window
stays). `test_undo_isolation.py` runs both through pytest when a bundle exists (`MIXAR_APP`
or `build/Dev`): `document` with `MIXAR_PER_TAB_UNDO` off, `isolation` with it on. Both must
pass on the per-tab branch.

## Structural presses

Run the same 18 presses against either binary with
`python tests/qa/undo_structural_probe.py --binary PATH --file DOCUMENT --trace trace.log`.
Use `--verify` for the four correctness checks on Mixar. Measure separately because
the serial writer oracle and the reference graph construction add real work.
With `MIXAR_APP` set, `test_undo_structural.py` also exercises single and shared
collections, an untouched animated modifier sharing a material with a copied
object, heavy shared arrays and a shared nested Geometry Nodes tree on keyed
meshes beside hidden, animated and curve objects (`--fixture dependencies`).
It checks state and work counts on every press. On membership changes the
geometry limit applies to actual Object, Mesh, Curve and Key updates. A Scene
or Collection geometry notification alone is allowed.

`updated_ids` contains type, original session UID, full name and three boolean
flags in geometry, transform and shading order. `updates` counts distinct IDs
and each flag per type across the callbacks for one press. Match names and
types across binaries, since UIDs belong to one process. An Object's geometry
flag also includes **any** recalc on its data. Shading includes animation.
These flags describe notifications. `evaluated` comes from the Mixar evaluator
and can count an ID in more than one pass. The shared fixture bounds that work
by stock's 551 notifications on reveal and 527 on hide. Only the twelve
revealed Objects and Meshes may have geometry flags on those presses.

A press compares every surviving owner against the destination after the
pre-handlers run. An empty recalc mask alone cannot prove equality. When a
complete destination index excludes a local Mesh or Object, the live probe
records only its identity and root (`removed_owner_only`). The serial oracle
checks absence independently and writes full runs. A destination-only ID
has no live run. Both cases still pass the tab and reference checks.
`probe_pinned_bytes` counts borrowed array bytes. `shared_headers` counts
elided chunk headers on matching history pages. Pages use history writer
boundaries even when the live writer can encode extra modifiers in parallel.

Object deletion can leave orphan meshes in Main. Compare `mesh_reads`
(native decodes) with `mesh_owners` (committed swaps, additions and removals)
and `mesh_uids` (the affected IDs in fixture runs). The shared observer can
keep an unchanged mesh when the Object is restored. In the animated fixture
the orphan with a material slot still reaches a tab-owned material. Its UID
must be absent from the eleven Mesh reads in either direction. Undoing duplication
actually drops the new meshes. Redo of parenting in the dependency fixture
must read no meshes, including the copy with a shape key. Bound geometry
updates to the copied meshes, twelve objects and one key. A render-setting batch swaps only the active
Scene and preserves the displayed layer and every ordered layer address.

`preview_jobs` and `capture_proof` are parts of `live_capture`. Likewise
`batch_setup`, `batch_index`, `batch_compare` and `batch_foreign` are parts of
`batch_plan`. During `batch_read`, `batch_direct_bytes` counts native DATA
read into its final allocation. A complete pinned Mesh payload at a chunk
boundary counts toward `reader_pinned_bytes` and leaves later DATA eligible
for direct reading. Ambiguous spans and reconstruction use the normal reader.
Publication breaks down into `batch_swap`,
`batch_link_sort`, `batch_caches_trees`, `batch_layers` and `batch_users_owners`.

On Linux compare `UNDO_RESOURCE` rows for the same phase across runs.
With graph tracing on, `graph_full` spans the stock builder pipeline for
each refusal. It excludes the optional seed and subsequent graph evaluation.
`minor` and `major` are page faults, `voluntary` and `involuntary` are context
switches, and CPU times include all threads in the process. Fields prefixed
with `thread_` cover only the calling thread. A negative value means sampling
failed. The nested phases overlap. `capture_snapshot` includes the library
scan, encode, indexes, witnesses and projection. Check `capture_context_indexes`
and `capture_layer_modes` for work after it. The single-scene ownership shortcut
reports `preflight_single`. Other checks report `preflight_route`, `preflight_map`
and `preflight_conflicts`. With evaluation tracing, `eval_setup`, `eval_copies`,
`eval_visibility` and `eval_execute` divide the evaluator into consecutive phases.
A wall-time spike without extra CPU or faults needs separate scheduling evidence. `tree_geometry_delta` is the net change in dirty Object count across
the batch node-tree update, before the reader expands component masks.

Compare `replay_mask` and `sync_parameters` with `retained_pending` and
`swapped_pending` before component expansion. `retained_geometry` and
`swapped_geometry` count Objects already carrying geometry at that point.
For per-tab reads, `created_pending` counts additions and `created_full` counts
those carrying Blender's full recalc mask. `retained_key_pairs` reports a
key or owner read independently after resolving its saved link to a reciprocal
live partner outside both the swap and removal sets.
`directional_swaps` counts adjacent membership changes with a full proof
that the only differences are layer state, visibility or reader caches.
`history_identical` counts retained metadata decisions backed by identical
adjacent memfile chunks. These keep live pending work. `kept_groups` counts
standalone groups kept by a reader witness. Swaps preserve saved and live
pending masks, directional push tags and the pose exception. A changed stack
or uncertain reference still requires full tags.

Match `STRUCT_STARTUP` and `STRUCT_DOCUMENT` to `scene_uid`, `layer_name`
and `graph`. Only updates inside `STRUCT_BEGIN` and `STRUCT_END` count
toward that press. `global_main`, `saved_main` and `scene_windows` distinguish
the current document, an unsaved startup scene and private graphs.
For pending bases
`recalc` is the union of original and evaluated flags, while `common` is the
intersection across bases. A zero mask with `explicit_cow` still requires work.
A source-only pose marker can expire when the live rig has returned to Object
mode with an aligned population or both addresses verified by the index. A saved destination
mode still requires the session checks.

For a refused mesh copy, `opaque_inputs` records mesh object (1), object
animation (2), mesh animation (4), shape key animation (8), constraints
(16), parent (32), library or override (64) and particle systems (128).
`first_modifier` is the first modifier type at capture. Removed owners
can already be freed by the time the graph checks its old bases.
For Geometry Nodes, `stock_group_users` counts modifier owners on the append
path whose group closure goes through the stock builder. Material handles and
the owner's own transform are allowed. External modifier dependencies, bakes
and time or scene inputs still need the residual object path. The stock probe
records cycle cuts before pruning. Operations use session UID, component type
and name, opcode, name and tag. Both directions compare relation flags, names
and multiplicity in order. The view-layer pass fills direct base slots before
the scene evaluation edge. The collection pass replays both membership orders
before the copy prerequisite. `test_graph_units.py` exercises first and shared
lights, a first constrained mesh, 20 membership changes and a 606-ID arrival.
`test_graph_order.py` exercises production capture, base dispatch and audited
ID lookups with fixture node rows and a stand-in certificate seal. The startup
scene and a scene with parents, a collection instance, a property target and
shared material slots must leave every unresolved count at zero. A missing
driver input must still refuse capture with `opaque_lookup`.
The ordering fixture drives the production preflight and publication routines
with duplicate layer and deep memberships, repeated material users, a mixed
108-owner arrival, parent order, a moved first base and a 300-base arrival.
A shader group shared by 15 user trees moves one user between indices 3 and
12 as an early owner leaves and returns. Check residual and mixed users,
nested groups, parallel nodes, unplaced users and malformed edges. The
fixture also checks arriving mesh bindings and a shared image that loses
its last residual user. It checks object replacement in both directions of a data link and refuses
a donor that changes builder kind.
The operator census requires `link_data` to patch after other edits.
`unit_added` and `unit_removed` count stock-built owners transferred or retired
by a successful patch. Retained producers must match at the cut. A surviving
consumer of a departing operation, an altered callback binding or an unsupported
cache still needs the full builder. The graph verifier compares the entire
result with a separate stock build. The arrival matrix requires both the first
and last users of a constrained mesh with repeated slots and of a point light
to use the patch. Adding a second user of the light must transfer only that
object. `certificate_payload` estimates the logical operation, name,
label and adjacency bytes before allocator overhead and owner metadata.
The reader discards the old certificate after the press. For a refused
`unit_boundary`, match its producer ID and operation to the corresponding
`boundaries` entry for the target UID, opcode, label, flags and unmatched side.

`history_index_hit` records reuse of the previous destination index.
`witness_source_index` is part of `capture_witnesses`. The nested
`swap_detach`, `swap_cache_index`, `swap_views` and `swap_restore_ids` phases
split `batch_swap`. Compare Linux thread CPU with elapsed time in each.
The structural probe keeps these lines in `swaps`. Compare `swap_replaced`,
`swap_new` and `swap_removed` with `reread`. Only the first two enter
`swap_restore_ids`, which reports recording, cache restore, address swap
and name registration times plus the slowest UID. For cached Python views,
`swap_python_wait` and `swap_python_release` are nested in `swap_views`.
The native wrapper fixture checks one outer lock acquisition across 48
objects, a scene and its two embedded owners, then zero on a repeat.
`dense_schedules` counts reader flushes selecting the stock scheduler.
The dense native replay compares callback traces and requires the next
single-owner edit to use sparse scheduling.

## Shared collection membership

`test_undo_press.py` also walks a shared collection across five scenes.
Its seven undos and seven redos check the structural presses and the
in-place moves and cursor-only steps on both sides of the removal.
The local fixture exercises Link Object Data under the flush verifier.
The shared selection case hides 64 members only on the other layer, makes 40
select-and-translate edits, undoes 20 and redoes 10. Every press must stay
in place with zero reader IDs and no relation rebuild. Layer selection and
visibility are authored on Bases. The displayed Base restores derived Object
flags after background setup, which otherwise leaves the last layer's flags.

Run `MIXAR_APP=/path/to/mixar pytest -q tests/undo_isolation/test_undo_shared_collection.py`.
Add `MIXAR_QA_WINDOWED=1` with a desktop to replay the 18 presses with a View3D
override and capture the observer after redraw in the test's temporary directory.
Headless operators use only the window and screen. Each case starts with factory
settings in a separate process.

A shared collection's membership follows the editing tab. Its other scenes keep
their own settings and surviving bases. The lab checks both scenes, the object
and mesh inventories, retained selection and active bases, and evaluated objects
after switching tabs. It also checks that a refusal leaves both tabs intact,
including when a pre-handler introduces a private user after the initial check.
The long walk runs on both the ordinary and reference readers. It checks
the author and tab of Duplicate, Parent and Delete, then compares all 18
positions for shared members, either parent location, a member also linked
directly to the author's master, and two independent observer scenes.
The dependency probes remove a parent chain and its data in one walk,
check receiving-tab links and unlinks, and require atomic refusal for
independent users and foreign edits. A shared child can gain a private
parent even when an orphan already points at the parent. An orphan
collection or object that takes references into both tabs must preserve
those references on refusal from either tab. Windowed replays capture
each observer after redraw.

## 2026-09-29: green on the current build, after one harness bug

First runs crashed the fork, the production bundle and stock Blender 5.2.0 intermittently
in the depsgraph after an undo or a redo. An ASAN build named the freed block: the Scene the
lab had pinned into the context with `temp_override(scene=…, view_layer=…)` around
`ed.undo` / `ed.redo`. A Python context override is a raw pointer; the memfile decode
replaces the Main and frees the old Scene, then the operator wrapper's post-call view-layer
update (`bpy_op_view_layer_update`) reads the stale override. Undo, redo and `undo_push`
therefore run under `temp_override(window, screen)` only. With that, the Dev build passes
the minimal probe 3/3 and the full lab 3/3 (16 of 16 document-mode checks), and
`test_document_wide_undo_is_what_the_build_does_today` is green. The production Ctrl-Z
crash of the same day went through the key-event path with no override and is NOT
reproduced by this lab; the GUI scenario in the QA harness plus the ASAN bundle is the
instrument for it. Knobs for bisecting: `MIXAR_UNDO_LAB_NO_FURNISH`,
`MIXAR_UNDO_LAB_NO_EDITMODE`, `MIXAR_UNDO_LAB_NO_B`, `MIXAR_UNDO_LAB_LEGACY`.

## 2026-09-29: M2 and M3 green behind `MIXAR_PER_TAB_UNDO=1`

The isolation contract is the build's behaviour with the flag on. P1–P4 (memfile steps,
M2), P5–P6 (edit-mode steps in C over A's memfile steps, M3) and three isolation-only
probes: P7 undo in C, a push in A, redo in C (C's redo survives another tab's push); P8 Edit
> Undo History jumps (`ed.undo_history(item=<stack index>)`, index from
`WindowManager.mixar_undo_history`) back to C's first edit and forward to its newest; P9
`undo_steps = 8`, twelve pushes in A, redo in C still works and C keeps eight of its own
steps (the per-tab reserve and the cursor pin in the step limit). 68 checks with the flag,
25 without. The `M3 P9 stack:` line prints the whole tagged stack after the limit ran.

## 2026-09-30: M4 green: the hold as a poll, Undo Whole Document

P10 registers the two run flags with `bpy.props` the way the chat module does (they land in
`id.system_properties`, the store the C side reads first) and checks the operators' polls in
C: its own run open, BUSY, AWAITING_INPUT or a raw custom property refuse undo, redo, history
and the whole-document entry; only A's run open leaves C free to undo but not to undo the
whole document; all idle allows everything. P11 runs `ed.undo_whole_document` (exec, no
dialog headless) after P9 left twelve A steps written while C stood one step back: A's newest
step AND C's redone object go, C's redo is alive, per-tab redo in A then in C brings both
back. 94 checks with the flag, 25 without. Fingerprints use `matrix_basis` (`matrix_world` is
evaluated data, reset by a full re-read until that scene's depsgraph runs).

## 2026-09-30: M5, on by default

The flag is on unless `MIXAR_PER_TAB_UNDO=0`; the pytest wrapper sets it to `0` for the
document contract. New isolation probes: P10e a window on a worker lane refuses everything;
P14 a global Text is left alone by a tab's undo; P13 the kill switch after a tab walk (the
classic undo re-reads every ID, no crash, the flag back on, every tab redone to its top);
P12 a closed tab stays closed under a tab's undo and comes back with the same `session_uid`
under Undo Whole Document. 112 checks with the flag, 25 without; the same 112 clean under
ASAN. The lab tolerates a tab that no longer exists (a closed tab is absent from the
fingerprint).
