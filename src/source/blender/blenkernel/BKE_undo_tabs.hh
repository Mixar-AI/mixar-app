/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Mixar: per-tab undo (design M1).
 *
 * A scene tab is a Blender Scene with its own chat session; worker lanes are
 * throwaway scenes tagged ``agentlane:*`` that belong to a tab. Memfile
 * steps carry an owner map keyed by ID session UID. Each tab claims the
 * IDs its scene reaches. Local roots outside the scenes also belong to
 * the tabs they point into. Multiple tab claims make an ID shared.
 */

#include <cstdint>
#include <string>

#include "BLI_set.hh"
#include "BLI_span.hh"

namespace blender {

struct bContext;
struct ID;
struct Main;
struct Scene;
struct ViewLayer;
struct UndoWalkIDs;
struct UndoUserFold;
struct UndoStack;
struct UndoStep;
struct wmWindowManager;

struct MemFile;

/** Tab id of a step pushed with no window (file load, internal pushes). */
constexpr uint32_t UNDO_TAB_DOCUMENT = 0u;
/** Owner value of an ID reachable from two or more tabs. */
constexpr uint32_t UNDO_TAB_SHARED = 0xFFFFFFFFu;
/** Owner value of an ID only a worker lane reaches (the lane scene itself and
 * what no tab reaches through it). A tab's walk never restores one: it keeps a
 * live lane as it is and never brings back a lane that is gone (a lane alive
 * when a step was written would otherwise come back on an undo onto that step,
 * with no run to own it; review 2026-10-01, R11). */
constexpr uint32_t UNDO_TAB_LANE = 0xFFFFFFFEu;
/** Design M3: the step limit keeps at least this many of a tab's own steps
 * (of those that exist) and never frees a tab's cursor step. */
constexpr int UNDO_TAB_MIN_STEPS = 8;

/** M5: per-tab undo is ON by default. ``MIXAR_PER_TAB_UNDO=0`` (or ``false`` /
 * ``off``) in the environment turns it off for the session, and the chat
 * module's config key ``per_tab_undo: false`` does the same at startup through
 * #BKE_undo_tabs_set_enabled (``WindowManager.mixar_per_tab_undo``). Gates the
 * tab walk, the hold, the history filter and the owner-map build; tags are
 * always recorded. */
bool BKE_undo_tabs_enabled();
bool BKE_undo_tabs_reference_reader();
enum class UndoRereadTags { Components, Directional, IdenticalMesh };
UndoRereadTags BKE_undo_tabs_reread_tags(ID &id);
/** Mandatory component tags even when an unrelated push consumed the edit tags. */
unsigned int BKE_undo_tabs_restore_flags(const ID &id);
void BKE_undo_tabs_tag_key_owner(Main *main, ID &id);
void BKE_undo_tabs_finish_live_restore(bContext *C, Main *bmain, bool batch);
bool BKE_undo_tabs_preload_has_refs(const UndoStep *step, Span<ID *> refs, std::string *reason);
/** The runtime kill switch. Turning it off forgets every tab's cursor; the
 * next document-wide walk re-reads every ID (see #BKE_undo_tabs_live_diverged). */
void BKE_undo_tabs_set_enabled(bool enabled);

/** Reset the post-handler result once after pre handlers, before the first
 * decode. Only a committed restore changes it, including a partial walk. */
void BKE_undo_tabs_begin_walk();
bool BKE_undo_tabs_last_walk_restored();

/** M5: after a tab walk the live document is no longer the state of the
 * stack's active step, until the next push encodes it again. A document-wide
 * walk in that window must re-read every ID: the reader's identical-chunk
 * shortcut compares adjacent steps against a live document it assumes to be
 * the active step's. */
void BKE_undo_tabs_note_tab_walk();
void BKE_undo_tabs_note_push();
bool BKE_undo_tabs_live_diverged();
/** True only for a document restore. Check #BKE_undo_tabs_last_walk_restored
 * before attributing a false result to a restored tab. */
void BKE_undo_tabs_note_document_walk();
bool BKE_undo_tabs_last_walk_was_document();

/** True for a worker lane scene (``mixie_session_id`` starts with ``agentlane:``)
 * or the agent preview's private render scene. */
bool BKE_undo_tab_scene_is_lane(const Scene *scene);
/** True for private render or animation preview scenes; neither owns a project undo tab. */
bool BKE_undo_tab_scene_is_internal_render(const Scene *scene);

/** The tab a scene belongs to: its own ``session_uid`` for a real tab, the
 * parent tab's for a lane (``mixar_workspace_main_session`` resolved against
 * the scenes' ``mixie_session_id``), #UNDO_TAB_DOCUMENT when unresolved. */
uint32_t BKE_undo_tab_uid_for_scene(Main *bmain, Scene *scene);

/** The tab of the context's window scene, #UNDO_TAB_DOCUMENT without a window. */
uint32_t BKE_undo_tab_uid_from_context(bContext *C);

/* M4: the hold. A tab whose own agent is mid-turn or holds an open backend
 * run refuses undo, redo and the history in its window: the undo operators'
 * own poll reads the scene's run flags, so the refusal holds with no modal,
 * no viewport lock and through menu search. The flags are the chat module's
 * Python-registered Scene properties, read here as IDProperties:
 * ``mixie_run_open`` (bool) and ``mixie_chat_state`` (enum, stored as the
 * item index of ``SESSION_STATE_ITEMS``: OFFLINE 0, CONNECTING 1, IDLE 2,
 * BUSY 3, MODIFYING 4, AWAITING_INPUT 5; pinned by
 * ``tests/test_undo_hold_state_indices.py``). */
constexpr int UNDO_TAB_STATE_BUSY = 3;
constexpr int UNDO_TAB_STATE_MODIFYING = 4;
constexpr int UNDO_TAB_STATE_AWAITING_INPUT = 5;
bool BKE_undo_tab_scene_is_working(const Scene *scene);
/** Any real tab working (lanes are credited to their tab). */
bool BKE_undo_tab_any_working(Main *bmain);
/** The scene name of a tab, empty when no scene has that ``session_uid``. */
std::string BKE_undo_tab_scene_name(Main *bmain, uint32_t tab_uid);

/** Opaque: ``session_uid -> tab_uid`` for every ID reachable from a tab, plus
 * the names of the shared ones (for messages and the harness). */
struct UndoOwnerMap;

/** Validate the live projection or rebuild the map. ``r_ms`` receives the
 * build time in milliseconds when not null. Never returns null. */
UndoOwnerMap *BKE_undo_owner_map_build(Main *bmain, double *r_ms,
                                      Set<uint32_t> *in_edit = nullptr,
                                      UndoWalkIDs *walk = nullptr,
                                      UndoUserFold *users = nullptr);
void BKE_undo_owner_map_free(UndoOwnerMap *map);
/** #UNDO_TAB_DOCUMENT when the ID is in no tab (global). */
uint32_t BKE_undo_owner_map_lookup(const UndoOwnerMap *map, uint32_t session_uid);
int BKE_undo_owner_map_size(const UndoOwnerMap *map);
int BKE_undo_owner_map_shared_count(const UndoOwnerMap *map);

/** An explicit tab for the next pushes, for pushes made on behalf of a tab
 * from a context whose window shows another (the agent executor's checkpoints
 * land from timers). Set before #ED_undo_push, cleared with 0 after it. */
uint32_t BKE_undo_tabs_push_override_set(uint32_t tab_uid);
uint32_t BKE_undo_tabs_push_tab(bContext *C);

/** Tag a freshly pushed step and, for a memfile step under the flag, attach
 * its owner map. ``C`` may lack a window (internal pushes): the tab is then
 * inherited from ``inherit_from`` when given. */
void BKE_undo_step_tab_annotate(UndoStep *us, bContext *C, Main *bmain, const UndoStep *inherit_from);
/** Live baseline for attributing collection links, unlinks and independent
 * orphan claims. Gaining a parent through a shared child alone leaves the
 * push with its author. Refresh after every walk and forget on stack clear. */
void BKE_undo_tabs_live_owners_note(Main *bmain, UndoUserFold *users = nullptr);
void BKE_undo_tabs_live_owners_forget();
/** Free what #BKE_undo_step_tab_annotate attached. */
void BKE_undo_step_tab_free(UndoStep *us);
void BKE_undo_tabs_begin_dyntopo(UndoStack *ustack);
/** Traverse newest first, charging each shared owner allocation only once. */
size_t BKE_undo_step_tab_memory(const UndoStep *us, Set<const UndoOwnerMap *> &counted);

/* -------------------------------------------------------------------- */
/* Partial restore (design M2).
 *
 * A per-tab undo restores ONE tab from a memfile step: IDs that tab owns are
 * read as today, everything else keeps its live datablock, whatever the
 * memfile says. The reader consults this process-wide state (undo is main
 * thread only) instead of new fields on the upstream read parameters. */

enum class UndoPartialDecision : int8_t {
  /** Not partial, or the tab's own ID: the reader's normal undo paths. */
  Restore = 0,
  /** Another tab's, global or shared: keep the live datablock as-is. */
  Keep = 1,
  /** In the memfile, not live, not the tab's: do not read it at all. */
  Skip = 2,
};

/** Arm a partial restore of ``tab_uid`` onto ``target`` (a memfile step of
 * ``ustack``) whose owner map was written with it (null, a step written with
 * per-tab undo off, refuses). The live map is built here from ``bmain``.
 *
 * A LOCAL datablock this tab reaches that another tab reaches too (now or at the
 * step), or that moved between tabs since the step, is a CONFLICT: restoring it
 * would change the other tab. A conflict is kept exactly as it is live when this
 * tab did not change it between the step and the live document (its memfile
 * chunks compared step by step, each change credited to the tab that pushed it:
 * a world HDRI copied into a new tab, a paint library node group, a material
 * another tab edits). Restore edits by this tab alone. Refuse conflicting or
 * unattributed changes and unsafe deletions, named in ``r_reason``. A single
 * author can remove members of restored shared collections and dependencies
 * reached through those removals. Retained IDs may reference them only
 * through disposable layer bases of the direct members.
 * A retained active base always prevents removal. What two other tabs
 * share, a library-linked datablock, or a type memfile undo never writes (a
 * Brush) refuses nothing. Returns false without arming on a refusal. */
bool BKE_undo_tabs_partial_begin(Main *bmain,
                                 const UndoStack *ustack,
                                 uint32_t tab_uid,
                                 const UndoStep *target,
                                 std::string *r_reason,
                                 bool allow_reuse = false);
/** The validation #BKE_undo_tabs_partial_begin performs, without arming: false
 * (and the reason) when the restore would be refused. */
bool BKE_undo_tabs_partial_check(Main *bmain,
                                 const UndoStack *ustack,
                                 uint32_t tab_uid,
                                 const UndoStep *target,
                                 std::string *r_reason);
/** The memfile of a memfile step (the step type is private to the editors):
 * registered by the memfile undo type, read by the conflict check above. */
using UndoTabsMemfileGetFn = const MemFile *(*)(const UndoStep *us);
bool BKE_undo_tabs_can_open(const UndoStep *step, std::string *reason = nullptr);
void BKE_undo_tabs_memfile_getter_set(UndoTabsMemfileGetFn fn, UndoTabsMemfileGetFn compact);
void BKE_undo_tabs_partial_end();
/** M4: arm a WHOLE-document restore (Edit > Undo Whole Document). After per-tab
 * walks the live document is no longer the state of the stack's active step, so
 * the reader's identical-chunk shortcut (adjacent steps only) cannot be trusted
 * for any tab: every ID is re-read, in place where it still lives. Ended by
 * #BKE_undo_tabs_partial_end; #BKE_undo_tabs_partial_tab is #UNDO_TAB_DOCUMENT. */
void BKE_undo_tabs_whole_document_begin();
/** After a walk's memfile decode (before #BKE_undo_tabs_partial_end): every
 * datablock the reader re-read now holds ``source``'s state. Collected until the
 * next memfile push takes them (#BKE_undo_tabs_walk_restored_take). */
void BKE_undo_tabs_walk_restored_note(const UndoStep *source);
/** At a memfile push: hand the walks' re-reads since the previous push to ``us``,
 * with the data of the objects in Edit Mode now. */
void BKE_undo_tabs_walk_restored_take(Main *main, UndoStep *us, Set<uint32_t> &&in_edit);
void BKE_undo_tabs_walk_restored_free(UndoStep *us);
/** A step was freed: drop the per-step change-check caches (a pointer may be reused). */
void BKE_undo_tabs_step_caches_forget(const UndoStep *step);
/** The stack was cleared. Drop pending attribution for the old document. */
void BKE_undo_tabs_walk_restored_forget();
bool BKE_undo_tabs_partial_active();
/** Committed reader population, including additions and removals. */
bool BKE_undo_tabs_read_uid(uint32_t uid);
/** Final linked Main only. Include rescued references and UI users. */
void BKE_undo_tabs_restore_users(Main *bmain, bool batch = false);
/** Only plain local owners with every outgoing reference in the new Main. */
bool BKE_undo_tabs_links_present(ID *id, const Set<ID *> &present);
uint32_t BKE_undo_tabs_partial_tab();
/** Attribute actual reads and deletions, never queries made by editor or name checks. */
void BKE_undo_tabs_partial_record(const ID &id);
Span<ID *> BKE_undo_tabs_batch_ids(Span<ID *> &dense, Scene *&active);
ViewLayer *BKE_undo_tabs_batch_layer();
bool BKE_undo_tabs_batch_absent(uint32_t uid);
void BKE_undo_tabs_batch_cancel();
void BKE_undo_tabs_batch_release_views(Span<ID *> originals);
void BKE_undo_tabs_batch_restored(ID &id);
void BKE_undo_tabs_record_data_address(uint32_t uid, uint64_t key, uint64_t address);
/** Only ID lists mixing restored and foreign names can need collision checks. */
void BKE_undo_tabs_partial_note_kept(short type);
bool BKE_undo_tabs_partial_has_kept(short type);
/** Drop only validated derived users before rescue. Finish layer sync after lib-link. */
bool BKE_undo_tabs_disposable_base(const void *slot);
void BKE_undo_tabs_detach_removed_bases(Main &main, bool live_batch = false);
void BKE_undo_tabs_sync_shared_layers(Main &main);
struct UndoTreeRecalc {
  ID *live = nullptr;
  unsigned int recalc = 0, up_to = 0;
};
/** Called only for a Restore decision with a live counterpart. A batch may
 * request selection-only publication. On success a non-null result borrows
 * the target Object bytes until publication. All other readers omit it. */
bool BKE_undo_tabs_partial_try_reuse(ID &id, const ID &stored, bool &metadata_only,
                                     UndoTreeRecalc *tree = nullptr,
                                     const char *reader_refusal = nullptr,
                                     const char **batch_selection = nullptr);
/** Filter historical visibility tags only after the complete live reuse proof. */
int BKE_undo_tabs_retained_recalc(const ID &id, int flags);
/** Mark the current decode as complete before allowing a subsequent reuse. */
void BKE_undo_tabs_partial_decoded(UndoStep *step, bool success);
struct Object;
bool BKE_undo_tabs_mesh_pending(const Object &ob);
bool BKE_undo_tabs_step_edit(const UndoStep *step, uint32_t uid);
bool BKE_undo_tabs_mode_preserved(const ID &id);
bool BKE_undo_tabs_mode_dependency(const ID &id);
bool BKE_undo_tabs_partial_source_valid();
/** Validate before modifying any transform. False leaves the reader path intact. */
void BKE_undo_tabs_verify_live(Main *bmain, const UndoStep *target, bContext *C);
bool BKE_undo_tabs_try_translation(Main *bmain, UndoStep *target, bool is_undo,
                                   bool *r_stable_rows, bool *r_cursor_only);
/** The reader's per-ID question. ``has_live`` = a datablock with that
 * session_uid exists in the old Main. */
UndoPartialDecision BKE_undo_tabs_partial_decide(uint32_t session_uid, bool has_live);

/** M3: true when every ID is the tab's own in the live document (a Scene: its
 * own tab) or global (reachable from no tab: a Text, a Brush, orphan data; M5).
 * A mode step (edit mesh, sculpt, paint, text) names the datablocks it touches;
 * the tab walk applies it unless one belongs to another tab, or is shared without
 * author approval (review 2026-10-02: an image a material copy shares
 * between tabs, painted in one of them). Names the offending one in ``r_reason``. */
bool BKE_undo_tabs_ids_owned(Main *bmain,
                             uint32_t tab_uid,
                             Span<ID *> ids,
                             std::string *r_reason,
                             const UndoStack *ustack,
                             const UndoStep *target);

/** The ``session_uid``s of ``ids`` a mode step walking tab ``tab_uid`` to ``target``
 * may name although they are shared with another tab: the author rule of the
 * memfile walk (only this tab changed them since the older of ``target`` and the
 * tab's cursor, and no other tab has an undone change to them). */
Set<uint32_t> BKE_undo_tabs_shared_ok(const UndoStack *ustack,
                                      uint32_t tab_uid,
                                      const UndoStep *target,
                                      Span<ID *> ids);

/** JSON array of the stack's steps, newest first, for the harness:
 * index (stack index, oldest = 0), name, type, tab_uid, skip, active, cursor
 * (the current tab's cursor step), memfile, owners, shared, shared_names,
 * owner_map_ms, owner_reused, last_reused and last_reread; current_tab is the window scene's tab. */
std::string BKE_undo_tabs_history_json(const wmWindowManager *wm);

}  // namespace blender
