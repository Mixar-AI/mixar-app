/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdint>
#include <string>

/** \file
 * \ingroup bke
 */

#include "BLI_enum_flags.hh"
#include "BLI_function_ref.hh"
#include "BLI_path_utils.hh"

#include "DNA_ID.h"
#include "DNA_listBase.h"
#include "DNA_userdef_types.h"

namespace blender {

struct Main;
struct UndoStep;
struct UndoType;
struct bContext;

/* IDs */
struct GreasePencil;
struct Main;
struct Mesh;
struct Object;
struct Scene;
struct Text;

/**
 * A per-undo push flag that determines extra behavior when pushing a non `memfile` undo step.
 *
 * The default is None (0), no special hints.
 */
enum class UndoEncodeHints {
  /** No hints. */
  None = 0,
  /**
   * When using undo systems that store data outside of edit-mode,
   * enable this when they should also store edit-mode data before their own data.
   *
   * Needed for example when tracking changes outside of edit-mode,
   * so it's possible to encode/decode changes to modifiers for e.g.
   */
  PreMemFileChanges = 1 << 1,
  /**
   * The non `memfile` undo step doesn't have any changes.
   *
   * This may be used to ensure mode-switching, for example:
   * entering the associated mode when loading the undo step.
   */
  HasMemFileChangesOnly = 1 << 2,
};
ENUM_OPERATORS(UndoEncodeHints);

struct UndoRefID {
  ID *ptr;
  char name[MAX_ID_NAME];
  char library_filepath_abs[FILE_MAX];
};
/* UndoRefID_Mesh & friends. */
#define UNDO_REF_ID_TYPE(ptr_ty) \
  struct UndoRefID_##ptr_ty { \
    struct ptr_ty *ptr; \
    char name[MAX_ID_NAME]; \
    char library_filepath_abs[FILE_MAX]; \
  }
UNDO_REF_ID_TYPE(GreasePencil);
UNDO_REF_ID_TYPE(Mesh);
UNDO_REF_ID_TYPE(Object);
UNDO_REF_ID_TYPE(Scene);
UNDO_REF_ID_TYPE(Text);
UNDO_REF_ID_TYPE(Image);
UNDO_REF_ID_TYPE(PaintCurve);

struct UndoStack {
  ListBaseT<UndoStep> steps;
  UndoStep *step_active;
  /**
   * The last memfile state read, used so we can be sure the names from the
   * library state matches the state an undo step was written in.
   */
  UndoStep *step_active_memfile;

  /**
   * Some undo systems require begin/end, see: #UndoType.step_encode_init
   *
   * \note This is not included in the 'steps' list.
   * That is done once end is called.
   */
  UndoStep *step_init;

  /**
   * Keep track of nested group begin/end calls,
   * within which all but the last undo-step is marked for skipping.
   */
  int group_level;

  /** Owned lazy Map<uint32_t, UndoStep *>. Tab walks leave step_active in place. */
  void *mixar_tab_cursors;
  /* Last comparison dictionary for exclusive IDs. Tab zero means a fresh full push. */
  UndoStep *mixar_reuse_source;
  uint32_t mixar_reuse_tab;
};

struct UndoStep {
  UndoStep *next, *prev;
  char name[64];
  const UndoType *type;
  /** Size in bytes of all data in step (not including the step). */
  size_t data_size;
  /** Users should never see this step (only use for internal consistency). */
  bool skip;
  /** A discarded redo state can still own chunks. Never use it as a mode baseline. */
  bool mixar_abandoned;
  /** Some situations require the global state to be stored, edge cases when exiting modes. */
  bool use_memfile_step;
  /**
   * When this is true, undo/memfile read code is allowed to re-use old data-blocks for unchanged
   * IDs, and existing depsgraphs. This has to be forbidden in some cases (like renamed IDs).
   */
  bool use_old_bmain_data;
  /** For use by undo systems that accumulate changes (mesh-sculpt & image-painting). */
  bool is_applied;
  /** Owning tab's Scene session UID, or zero for document and retired steps. */
  uint32_t mixar_tab_uid;
  /** Original author for change attribution, even on abandoned branches. */
  uint32_t mixar_author_uid;
  struct UndoOwnerMap *mixar_owners;
  /** Walk attribution can outlive a pruned step. Never identify it by a recycled address. */
  uint64_t mixar_serial;
  /** Work counters for the existing native QA history. */
  double mixar_owner_ms;
  bool mixar_owner_hit;
  bool mixar_last_translation;
  /** Blender's type callback returns void. Set only for a failed memfile decode. */
  bool mixar_decode_failed;
  const char *mixar_declined; /* Literal or step-owned detail. Null on success. */
  char mixar_detail[192];
  int mixar_last_reused;
  int mixar_last_reread;
  /* DNA type codes and counts, including IDs removed from Main. */
  struct {
    short code;
    int count;
  } mixar_read_types[64];
  int mixar_read_type_count;
  bool mixar_live_batch;
  /** Owned cursor snapshot for whole-document walks. Null when no tab was behind. */
  void *mixar_cursors;
  /** Owned map crediting intervening tab restores to their source steps. */
  void *mixar_walk_restored;
  /* Over alloc 'type->struct_size'. */
};

enum eUndoStepDir {
  STEP_REDO = 1,
  STEP_UNDO = -1,
  STEP_INVALID = 0,
};

enum eUndoPushReturn {
  UNDO_PUSH_RET_FAILURE = 0,
  UNDO_PUSH_RET_SUCCESS = (1 << 0),
  UNDO_PUSH_RET_OVERRIDE_CHANGED = (1 << 1),
};
ENUM_OPERATORS(eUndoPushReturn)

using UndoTypeForEachIDRefFn = void (*)(void *user_data, UndoRefID *id_ref);

struct UndoType {
  UndoType *next, *prev;
  /**
   * Identifier for the undo type, also exposed as the RNA enum identifier.
   * Use upper-case with underscore separated words (e.g. "EDIT_ARMATURE").
   */
  const char *identifier;

  /**
   * When undefined, we don't consider this undo type for context checks.
   * Operators must explicitly set the undo type and handle adding the undo step.
   * This is needed when tools operate on data which isn't the primary mode
   * (eg, paint-curve in sculpt mode).
   */
  bool (*poll)(bContext *C);

  /**
   * None of these callbacks manage list add/removal.
   *
   * Note that 'step_encode_init' is optional,
   * some undo types need to perform operations before undo push finishes.
   */
  void (*step_encode_init)(bContext *C, UndoStep *us);

  bool (*step_encode)(bContext *C, Main *bmain, UndoStep *us);

  /**
   * \param is_final: whether the step being decoded is the target undo step being restored.
   */
  void (*step_decode)(bContext *C, Main *bmain, UndoStep *us, eUndoStepDir dir, bool is_final);

  /**
   * \note When freeing all steps,
   * free from the last since #BKE_UNDOSYS_TYPE_MEMFILE
   * will merge with the next undo type in the list.
   */
  void (*step_free)(UndoStep *us);

  /**
   * This callback ensures data-block (ID) references are valid before use.
   *
   * Some undo systems need to reference data-blocks, however these pointers are not stable and
   * may have changed when restoring the undo-step (when the data-block creation was undone, then
   * redone, for example)
   *
   * To support this use case, this callback supports a generic method of ensuring data-block
   * pointers are valid before use.
   *
   * \see #UndoRefID for implementation details.
   */
  void (*step_foreach_ID_ref)(UndoStep *us,
                              UndoTypeForEachIDRefFn foreach_ID_ref_fn,
                              void *user_data);

  /** Information for the generic undo system to refine handling of this specific undo type. */
  uint flags;

  /**
   * The size of the undo struct 'inherited' from #UndoStep for that specific type. Used for
   * generic allocation in BKE's `undo_system.cc`.
   */
  size_t step_size;
};

/** #UndoType.flag bit-flags. */
enum eUndoTypeFlags {
  /**
   * This undo type `encode` callback needs a valid context, it will fail otherwise.
   * \note Callback is still supposed to properly deal with a null context pointer.
   */
  UNDOTYPE_FLAG_NEED_CONTEXT_FOR_ENCODE = 1 << 0,

  /**
   * When the active undo step is of this type, it must be read before loading other undo steps.
   *
   * This is typically used for undo systems that store both before/after states.
   */
  UNDOTYPE_FLAG_DECODE_ACTIVE_STEP = 1 << 1,

  /**
   * This undo system is compatible with an initial `memfile` step
   * (it can co-exist with global undo). See: #UndoEncodeHints::PreMemFileChanges.
   */
  UNDOTYPE_FLAG_ENCODE_PRE_MEMFILE_SUPPORTED = 1 << 2,
};

/* -------------------------------------------------------------------- */
/** \name Public Undo Types
 *
 * Expose since we need to perform operations on specific undo types (rarely).
 * \{ */

extern const UndoType *BKE_UNDOSYS_TYPE_IMAGE;
extern const UndoType *BKE_UNDOSYS_TYPE_MEMFILE;
extern const UndoType *BKE_UNDOSYS_TYPE_PAINTCURVE;
extern const UndoType *BKE_UNDOSYS_TYPE_PARTICLE;
extern const UndoType *BKE_UNDOSYS_TYPE_SCULPT;
extern const UndoType *BKE_UNDOSYS_TYPE_TEXT;

/** \} */

#define BKE_UNDOSYS_TYPE_IS_MEMFILE_SKIP(ty) ELEM(ty, BKE_UNDOSYS_TYPE_IMAGE)

UndoStack *BKE_undosys_stack_create();
void BKE_undosys_stack_destroy(UndoStack *ustack);
void BKE_undosys_stack_clear(UndoStack *ustack);
void BKE_undosys_stack_clear_active(UndoStack *ustack);
/* name optional */
bool BKE_undosys_stack_has_undo(const UndoStack *ustack, const char *name);
/**
 * Returns true if there is a redo step from the stack's active step.
 */
bool BKE_undosys_stack_has_redo(const UndoStack *ustack);
void BKE_undosys_stack_init_from_main(UndoStack *ustack, Main *bmain);
/* Called after #BKE_undosys_stack_init_from_main. */
void BKE_undosys_stack_init_from_context(UndoStack *ustack, bContext *C);
UndoStep *BKE_undosys_stack_active_with_type(UndoStack *ustack, const UndoType *ut);
UndoStep *BKE_undosys_stack_init_or_active_with_type(UndoStack *ustack, const UndoType *ut);
/**
 * \param steps: Limit the number of undo steps.
 * \param memory_limit: Limit the amount of memory used by the undo stack.
 */
void BKE_undosys_stack_limit_steps_and_memory(UndoStack *ustack, int steps, size_t memory_limit);
#define BKE_undosys_stack_limit_steps_and_memory_defaults(ustack) \
  BKE_undosys_stack_limit_steps_and_memory(ustack, U.undosteps, size_t(U.undomemory) * 1024 * 1024)

void BKE_undosys_stack_group_begin(UndoStack *ustack);
void BKE_undosys_stack_group_end(UndoStack *ustack);

/**
 * Only some UndoType's require init.
 */
UndoStep *BKE_undosys_step_push_init_with_type(UndoStack *ustack,
                                               bContext *C,
                                               const char *name,
                                               const UndoType *ut);
UndoStep *BKE_undosys_step_push_init(UndoStack *ustack, bContext *C, const char *name);

/**
 * \param C: Can be nullptr from some callers if their encoding function doesn't need it
 */
eUndoPushReturn BKE_undosys_step_push_with_type(
    UndoStack *ustack, bContext *C, const char *name, UndoEncodeHints hints, const UndoType *ut);
eUndoPushReturn BKE_undosys_step_push(UndoStack *ustack,
                                      bContext *C,
                                      const char *name,
                                      UndoEncodeHints hints);

UndoStep *BKE_undosys_step_find_by_name_with_type(UndoStack *ustack,
                                                  const char *name,
                                                  const UndoType *ut);
UndoStep *BKE_undosys_step_find_by_type(UndoStack *ustack, const UndoType *ut);
UndoStep *BKE_undosys_step_find_by_name(UndoStack *ustack, const char *name);

/**
 * Return direction of the undo/redo from `us_reference` (or `ustack->step_active` if nullptr), and
 * `us_target`.
 *
 * \note If `us_reference` and `us_target` are the same, we consider this is an undo.
 *
 * \return -1 for undo, 1 for redo, 0 in case of error.
 */
eUndoStepDir BKE_undosys_step_calc_direction(const UndoStack *ustack,
                                             const UndoStep *us_target,
                                             const UndoStep *us_reference);

/**
 * Undo/Redo until the given `us_target` step becomes the active (currently loaded) one.
 *
 * \note Unless `us_target` is a 'skipped' one and `use_skip` is true, `us_target`
 * will become the active step.
 *
 * \note In case `use_skip` is true, the final target will always be **beyond** the given one
 * (if the given one has to be skipped).
 *
 * \param us_reference: If nullptr, will be set to current active step in the undo stack.
 * Otherwise, it is assumed to match the current state, and will be used as basis for the undo/redo
 * process (i.e. all steps in-between `us_reference` and `us_target` will be processed).
 * \param r_decode_failed: Distinguish a failed restore from an exhausted walk.
 */
bool BKE_undosys_step_load_data_ex(
    UndoStack *ustack, bContext *C, UndoStep *us_target, UndoStep *us_reference, bool use_skip,
    bool *r_decode_failed = nullptr);
/**
 * Undo/Redo until the given `us_target` step becomes the active (currently loaded) one.
 */
bool BKE_undosys_step_load_data(UndoStack *ustack, bContext *C, UndoStep *us_target);
/**
 * Undo/Redo until the step matching given `index` in the undo stack becomes the active
 * (currently loaded) one.
 */
bool BKE_undosys_step_load_from_index(UndoStack *ustack, bContext *C, int index);

/**
 * Undo until `us_target` step becomes the active (currently loaded) one.
 *
 * \warning This function assumes that the given target step is _before_ current active one.
 *
 * \note Unless `us_target` is a 'skipped' one and `use_skip` is true,
 * `us_target` will become the active step.
 *
 * \note In case `use_skip` is true, the final target will always be **before** the given one
 * (if the given one has to be skipped).
 */
bool BKE_undosys_step_undo_with_data_ex(UndoStack *ustack,
                                        bContext *C,
                                        UndoStep *us_target,
                                        bool use_skip);
/**
 * Undo until `us_target` step becomes the active (currently loaded) one.
 *
 * \note See #BKE_undosys_step_undo_with_data_ex for details.
 */
bool BKE_undosys_step_undo_with_data(UndoStack *ustack, bContext *C, UndoStep *us_target);
/**
 * Undo one step from current active (currently loaded) one.
 */
bool BKE_undosys_step_undo(UndoStack *ustack, bContext *C);

/* Mixar per-tab undo (M2). Walk ONE tab's history: undo restores the tab from
 * the newest step tagged with it before the tab's cursor, redo from the next
 * one after; other tabs' datablocks, the window and the screens are never
 * touched (BKE_undo_tabs.hh, the partial restore). `r_reason` receives why a
 * walk did nothing ("nothing to undo in this tab", shared datablocks, an
 * unsupported step type). */
bool BKE_undosys_tab_step_undo(UndoStack *ustack, bContext *C, uint32_t tab_uid, std::string *r_reason);
bool BKE_undosys_tab_step_redo(UndoStack *ustack, bContext *C, uint32_t tab_uid, std::string *r_reason);
/** Review 2026-10-01: would the tab's next undo/redo be accepted? The checks
 * the walk makes, none of the work: the caller asks before anything with a side
 * effect (killing jobs, the pre handlers) so a refusal leaves everything as it
 * was. */
bool BKE_undosys_tab_step_check(
    UndoStack *ustack, bContext *C, uint32_t tab_uid, eUndoStepDir dir, std::string *r_reason);
/** The step a tab currently reflects (its cursor), or `step_active` when it is at the top. */
UndoStep *BKE_undosys_tab_cursor(UndoStack *ustack, uint32_t tab_uid);
/** True while the tab's cursor is behind its newest step (a redo is available for it). */
bool BKE_undosys_tab_has_redo(UndoStack *ustack, uint32_t tab_uid);
/** Mixar: the tab walked back in its own history behind the document's active
 * step (an own step sits between its cursor and the active step): one document
 * step back from the active step would bring its undone work back. */
bool BKE_undosys_tab_is_walked_back(UndoStack *ustack, uint32_t tab_uid);
/** M5: the tab has an own step before its cursor to walk back to (false at
 * the reserve floor and for a tab with no steps yet). */
bool BKE_undosys_tab_has_undo(UndoStack *ustack, uint32_t tab_uid);
/** M4: forget every tab's cursor (after a whole-document walk every tab stands
 * at the document's active step). */
void BKE_undosys_tab_cursors_clear(UndoStack *ustack);
/** M4: the cursors as they were when ``from`` was pushed (cleared when none). */
void BKE_undosys_tab_cursors_restore(UndoStack *ustack, const UndoStep *from);
/** M3: walk the tab to ``target`` (one of its own steps) one tagged step at a
 * time, in either direction; the Undo History entry of a tab. */
bool BKE_undosys_tab_step_load(
    UndoStack *ustack, bContext *C, uint32_t tab_uid, UndoStep *target, std::string *r_reason);

/**
 * Redo until `us_target` step becomes the active (currently loaded) one.
 *
 * \warning This function assumes that the given target step is _after_ current active one.
 *
 * \note Unless `us_target` is a 'skipped' one and `use_skip` is true,
 * `us_target` will become the active step.
 *
 * \note In case `use_skip` is true, the final target will always be **after** the given one
 * (if the given one has to be skipped).
 */
bool BKE_undosys_step_redo_with_data_ex(UndoStack *ustack,
                                        bContext *C,
                                        UndoStep *us_target,
                                        bool use_skip);
/**
 * Redo until `us_target` step becomes the active (currently loaded) one.
 *
 * \note See #BKE_undosys_step_redo_with_data_ex for details.
 */
bool BKE_undosys_step_redo_with_data(UndoStack *ustack, bContext *C, UndoStep *us_target);
/**
 * Redo one step from current active one.
 */
bool BKE_undosys_step_redo(UndoStack *ustack, bContext *C);

/**
 * Useful when we want to diff against previous undo data but can't be sure the types match.
 */
UndoStep *BKE_undosys_step_same_type_next(UndoStep *us);
/**
 * Useful when we want to diff against previous undo data but can't be sure the types match.
 */
UndoStep *BKE_undosys_step_same_type_prev(UndoStep *us);

/* Type System. */

/**
 * Run `fn` for each registered undo type, in registration order.
 *
 * `fn` returns `true` to keep looping, `false` to break.
 *
 * \return `false` if `fn` broke the loop, otherwise `true`.
 */
bool BKE_undosys_type_foreach(FunctionRef<bool(const UndoType *ut)> fn);

/**
 * Similar to #WM_operatortype_append
 */
UndoType *BKE_undosys_type_append(void (*undosys_fn)(UndoType *));
void BKE_undosys_type_free_all();

/**
 * The undo type used for an undo push with this context,
 * #BKE_UNDOSYS_TYPE_MEMFILE is the catch-all when no mode specific type matches.
 */
const UndoType *BKE_undosys_type_from_context(bContext *C);

/* ID Accessor. */

#if 0 /* functionality is only used internally for now. */
void BKE_undosys_foreach_ID_ref(UndoStack *ustack,
                                UndoTypeForEachIDRefFn foreach_ID_ref_fn,
                                void *user_data);
#endif

void BKE_undosys_print(UndoStack *ustack);

}  // namespace blender
