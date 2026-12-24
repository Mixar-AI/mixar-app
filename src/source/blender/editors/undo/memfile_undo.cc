/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edundo
 *
 * Wrapper between `ED_undo.hh` and `BKE_undo_system.hh` API's.
 */

#include "CLG_log.h"

#include "BLI_sys_types.hh"

#include "BLI_ghash.hh"
#include "BLI_listbase.hh"
#include "BLI_set.hh"

#include "DNA_ID.h"
#include "DNA_collection_types.h"
#include "DNA_mesh_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BKE_blender_undo.hh"
#include "BKE_compositor.hh"
#include "BKE_context.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_node.hh"
#include "BKE_preview_image.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
#include "BKE_scene_runtime.hh"
#include "BKE_undo_system.hh"
#include "BKE_undo_tabs.hh"
#include "BKE_undo_profile.hh"

#include "../depsgraph/DEG_depsgraph.hh"

#include "WM_api.hh"
#include "WM_stall_monitor.hh"
#include "WM_types.hh"

#include "ED_mesh.hh"
#include "ED_object.hh"
#include "ED_render.hh"
#include "ED_undo.hh"
#include "ED_util.hh"

#include "../blenloader/BLO_undofile.hh"

#include "undo_intern.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Implements ED Undo System
 * \{ */

struct MemFileUndoStep {
  UndoStep step;
  MemFileUndoData *data;
};

static bool memfile_undosys_poll(bContext *C)
{
  /* other poll functions must run first, this is a catch-all. */

  if ((U.uiflag & USER_GLOBALUNDO) == 0) {
    return false;
  }

  /* Allow a single memfile undo step (the first). */
  UndoStack *ustack = ED_undo_stack_get();
  if ((ustack->step_active != nullptr) && (ED_undo_is_memfile_compatible(C) == false)) {
    return false;
  }
  return true;
}

static bool memfile_undosys_step_encode(bContext *C, Main *bmain, UndoStep *us_p)
{
  MemFileUndoStep *us = reinterpret_cast<MemFileUndoStep *>(us_p);

  UndoStack *ustack = ED_undo_stack_get();

  if (bmain->is_memfile_undo_flush_needed) {
    Mixar_StallScope scope("undo", "Blender edit flush");
    ED_editors_flush_edits_ex(bmain, true);
  }

  MemFileUndoStep *us_prev = reinterpret_cast<MemFileUndoStep *>(
      BKE_undosys_step_find_by_type(ustack, BKE_UNDOSYS_TYPE_MEMFILE));
  {
    Mixar_StallScope scope("undo", "memfile encode");
    us->data = BKE_memfile_undo_encode(bmain, us_prev ? us_prev->data : nullptr);
  }
  if (us->data->memfile.chunks.is_empty()) {
    BKE_memfile_undo_free(us->data);
    us->data = nullptr;
    bmain->is_memfile_undo_written = false;
    bmain->use_memfile_full_barrier = true;
    ustack->mixar_reuse_source = nullptr;
    BKE_report(C ? CTX_wm_reports(C) : nullptr, RPT_WARNING, "Could not save the undo step");
    return false;
  }
  us->step.data_size = us->data->undo_size;

  /* Store the fact that we should not re-use old data with that undo step, and reset the Main
   * flag. */
  us->step.use_old_bmain_data = !bmain->use_memfile_full_barrier;
  bmain->use_memfile_full_barrier = false;

  return true;
}

static int memfile_undosys_step_id_reused_cb(LibraryIDLinkCallbackData *cb_data)
{
  ID *self_id = cb_data->self_id;
  ID *owner_id = cb_data->owner_id;
  ID **id_pointer = cb_data->id_pointer;
  /* Embedded IDs share their owner's reuse status. */
  BLI_assert((owner_id->tag & ID_TAG_UNDO_OLD_ID_REUSED_UNCHANGED) != 0);
  UNUSED_VARS_NDEBUG(owner_id);

  ID *id = *id_pointer;
  if (id != nullptr && !ID_IS_LINKED(id) && (id->tag & ID_TAG_UNDO_OLD_ID_REUSED_UNCHANGED) == 0) {
    bool do_stop_iter = true;
    if (self_id->id_type() == ID_OB) {
      Object *ob_self = id_cast<Object *>(self_id);
      if (ob_self->type == OB_ARMATURE) {
        if (ob_self->data == id) {
          BLI_assert(id->id_type() == ID_AR);
          if (ob_self->pose != nullptr) {
            /* We have a changed/re-read armature used by an unchanged armature object: our beloved
             * Bone pointers from the object's pose need their usual special treatment. */
            ob_self->pose->flag |= POSE_RECALC;
          }
        }
        else {
          /* Cannot stop iteration until we checked ob_self->data pointer... */
          do_stop_iter = false;
        }
      }
    }

    return do_stop_iter ? IDWALK_RET_STOP_ITER : IDWALK_RET_NOP;
  }

  return IDWALK_RET_NOP;
}

/**
 * Mixar per-tab undo (review 2026-10-02): a tab's partial restore frees the
 * edit-mode data of that tab's objects only. #ED_editors_exit frees every
 * object's, unsaved: an object another tab left in edit mode (the user modelled
 * in tab A, switched to tab B without leaving edit mode, pressed Ctrl-Z there)
 * lost every edit since the last memfile step and dropped out of edit mode. The
 * walk keeps that tab's datablocks as they are, its edit-mode data with them.
 */
static CLG_LogRef LOG_TABS = {"undo.tabs"};

static int memfile_undosys_editors_exit(Main *bmain)
{
  if (!BKE_undo_tabs_partial_active() || BKE_undo_tabs_partial_tab() == UNDO_TAB_DOCUMENT) {
    ED_editors_exit(bmain, false);
    return 0;
  }
  auto restored = [](const ID *id) {
    return id != nullptr &&
           BKE_undo_tabs_partial_decide(id->session_uid, true) == UndoPartialDecision::Restore;
  };
  int kept = 0;
  for (Object &ob : bmain->objects) {
    if (ob.mode != OB_MODE_OBJECT) {
      BKE_undo_tabs_partial_disable_reuse();
    }
    if (restored(&ob.id) || restored(static_cast<const ID *>(ob.data))) {
      if (ed::object::editmode_free_ex(bmain, &ob)) {
        DEG_id_tag_update(&ob.id, ID_RECALC_TRANSFORM | ID_RECALC_GEOMETRY);
      }
    }
    else if (ob.mode & (OB_MODE_EDIT | OB_MODE_SCULPT)) {
      kept++; /* kept with unflushed mode data (edit mesh, sculpt session) */
    }
  }
  ED_mesh_mirror_spatial_table_end(nullptr);
  ED_mesh_mirror_topo_table_end(nullptr);
  if (kept > 0) {
    CLOG_DEBUG(&LOG_TABS, "%d object(s) of other tabs kept in edit mode", kept);
  }
  return kept;
}

#include "memfile_undo_history.hh"

/* These graphs live outside the scene graph map. They can refer to
 * replaced data even when the Scene and Main addresses are unchanged. */
static void memfile_release_auxiliary_graphs(Scene &scene)
{
  if (bke::compositor::is_enabled(scene, bke::compositor::ExecutionMode::Preview)) {
    auto &preview = scene.runtime->compositor.preview_depsgraph;
    DEG_graph_free(preview);
    preview = nullptr;
  }
  if (auto &graph = scene.runtime->sequencer.depsgraph) {
    DEG_graph_free(graph);
    graph = nullptr;
  }
}

static void memfile_undosys_step_decode(
    bContext *C, Main *bmain, UndoStep *us_p, const eUndoStepDir undo_direction, bool /*is_final*/)
{
  BLI_assert(undo_direction != STEP_INVALID);

  bool use_old_bmain_data = true;

  if (USER_DEVELOPER_TOOL_TEST(&U, use_undo_legacy) || !(U.uiflag & USER_GLOBALUNDO)) {
    use_old_bmain_data = false;
  }
  else if (undo_direction == STEP_REDO) {
    /* The only time we should have to force a complete redo is when current step is tagged as a
     * redo barrier.
     * If previous step was not a memfile one should not matter here, current data in old bmain
     * should still always be valid for unchanged data-blocks. */
    if (us_p->use_old_bmain_data == false) {
      use_old_bmain_data = false;
    }
  }
  else if (undo_direction == STEP_UNDO) {
    /* Here we do not care whether current step is an undo barrier, since we are coming from
     * 'the future' we can still re-use old data. However, if *next* undo step
     * (i.e. the one immediately in the future, the one we are coming from)
     * is a barrier, then we have to force a complete undo.
     * Note that non-memfile undo steps **should** not be an issue anymore, since we handle
     * fine-grained update flags now.
     */
    UndoStep *us_next = us_p->next;
    if (us_next != nullptr) {
      if (us_next->use_old_bmain_data == false) {
        use_old_bmain_data = false;
      }
    }
  }

  us_p->mixar_last_translation = false;
  us_p->mixar_live_batch = false;
  us_p->mixar_declined = use_old_bmain_data ? "document" : "full barrier";
  UndoProfile phases;
  const char *inject = std::getenv("MIXAR_UNDO_FAIL_DECODE");
  const bool failing = inject && STREQ(inject, "1");
  if (use_old_bmain_data && !failing && BKE_undo_tabs_partial_tab() != UNDO_TAB_DOCUMENT) {
    ED_preview_kill_jobs_for_undo(CTX_wm_manager(C), bmain);
    Mixar_StallScope scope("undo", "translation proof");
    BKE_undo_tabs_verify_live(bmain);
    phases.mark("live_capture");
    if (BKE_undo_tabs_try_translation(bmain, us_p, undo_direction == STEP_UNDO)) {
      /* ID.us is deliberately absent from undo DNA, including user_clear(). */
      BKE_undo_tabs_finish_live_restore(C, bmain, false);
      DEG_tag_on_visible_update(bmain, false);
      ED_mesh_mirror_spatial_table_end(nullptr);
      ED_mesh_mirror_topo_table_end(nullptr);
      ED_editors_init_for_undo(bmain);
      for (Scene &scene : bmain->scenes) {
        memfile_release_auxiliary_graphs(scene);
      }
      phases.mark("in_place");
      BKE_undo_tabs_restore_users(bmain);
      phases.mark("users");
      memfile_mark_applied(us_p);
      WM_event_add_notifier(C, NC_SCENE | ND_LAYER_CONTENT, CTX_data_scene(C));
      return;
    }
  }
  phases.mark("proof");
  GHash *depsgraphs = nullptr;
  int kept_in_edit_mode = 0;
  bool need_preview_render_restart = false;
  MemFileUndoStep *us = reinterpret_cast<MemFileUndoStep *>(us_p);
  {
    Mixar_StallScope scope("undo", "memfile decode");
    auto setup = [&]() {
      UndoProfile setup_phase;
      if (use_old_bmain_data) {
        depsgraphs = BKE_scene_undo_depsgraphs_extract(bmain);
      }
      kept_in_edit_mode = memfile_undosys_editors_exit(bmain);
      if (!use_old_bmain_data || BKE_undo_tabs_partial_tab() == UNDO_TAB_DOCUMENT) {
        ED_preview_kill_jobs_for_undo(CTX_wm_manager(C), bmain);
      }
      need_preview_render_restart = bmain->need_preview_render_restart;
      setup_phase.mark("extract_exit");
    };
    us_p->mixar_live_batch = use_old_bmain_data && !failing && us->data &&
                              BLO_undo_read_batch(*bmain, us->data->memfile, undo_direction, setup);
    if (us_p->mixar_live_batch) {
      BKE_undo_tabs_finish_live_restore(C, bmain, true);
      /* Same visibility refresh as BKE_memfile_undo_decode, without time. */
      DEG_tag_on_visible_update(bmain, false);
    }
    const bool decoded = us_p->mixar_live_batch ||
                         (us->data && BLO_undo_decode_with_setup(&us->data->memfile, setup, [&]() {
                           return BKE_memfile_undo_decode(us->data, undo_direction, use_old_bmain_data, C);
                         }));
    phases.mark("reader_inclusive");
    BKE_undo_tabs_partial_decoded(us_p, decoded && use_old_bmain_data);
    if (!decoded) {
      if (depsgraphs) {
        BKE_scene_undo_depsgraphs_restore(CTX_data_main(C), depsgraphs);
      }
      us_p->mixar_decode_failed = true;
      us_p->mixar_declined = "decode failed";
      return;
    }
  }

  memfile_mark_applied(us_p);
  /* Only the full reader replaces Main. */
  bmain = CTX_data_main(C);
  if (kept_in_edit_mode > 0) {
    /* Mixar per-tab undo (the invariant test, 2026-10-02): another tab's object kept
     * its edit-mode data across this tab's restore, but the new Main starts with
     * no "flush needed": the next memfile step skipped the flush and was written
     * without that tab's edit-mode work, which an undo onto it then lost. */
    bmain->is_memfile_undo_flush_needed = true;
  }
  ED_editors_init_for_undo(bmain);

  /* Preserve interrupted previews across Main replacement. */
  bmain->need_preview_render_restart |= need_preview_render_restart;

  if (use_old_bmain_data) {
    Mixar_StallScope scope("undo", "graph restore and tag");
    /* Restore previous depsgraphs into current bmain. */
    BKE_scene_undo_depsgraphs_restore(bmain, depsgraphs);
    phases.mark("editors_graph_restore");

    /* We need to inform depsgraph about re-used old IDs that would be using newly read
     * data-blocks, at least evaluated copies need to be updated... */
    ID *id = nullptr;
    FOREACH_MAIN_ID_BEGIN (bmain, id) {
      /* The callback's only effect is POSE_RECALC for an armature object's
       * changed armature data. No other owner embeds an Object. */
      if ((id->tag & ID_TAG_UNDO_OLD_ID_REUSED_UNCHANGED) && id->id_type() == ID_OB &&
          id_cast<Object *>(id)->type == OB_ARMATURE)
      {
        BKE_library_foreach_ID_link(
            bmain, id, memfile_undosys_step_id_reused_cb, nullptr, IDWALK_READONLY);
      }

      if (id->id_type() == ID_SCE) {
        memfile_release_auxiliary_graphs(*id_cast<Scene *>(id));
      }

      /* Foreign pushes can consume this tab's directional flags. Include
       * the components of each swapped owner and embedded ID. */
      const bool reread = (id->tag & ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE) != 0;
      const bool replaced = reread && BKE_undo_tabs_partial_active();
      const uint sync = reread ? uint(ID_RECALC_SYNC_TO_EVAL) : 0u;
      if (replaced && id->id_type() == ID_KE) {
        BKE_undo_tabs_tag_key_owner(bmain, *id);
      }
      uint recalc_flags = id->recalc | (replaced ? BKE_undo_tabs_restore_flags(*id) : sync);
      /* Tag depsgraph to update data-block for changes that happened between the
       * current and the target state, see direct_link_id_restore_recalc(). */
      if (recalc_flags != 0) {
        DEG_id_tag_update_ex(bmain, id, recalc_flags);
      }

      bNodeTree *nodetree = bke::node_tree_from_id(id);
      if (nodetree != nullptr) {
        recalc_flags = nodetree->id.recalc | sync;
        if (replaced) {
          recalc_flags |= BKE_undo_tabs_restore_flags(nodetree->id);
        }
        if (recalc_flags != 0) {
          DEG_id_tag_update_ex(bmain, &nodetree->id, recalc_flags);
        }
      }
      if (id->id_type() == ID_SCE) {
        Scene *scene = id_cast<Scene *>(id);
        if (scene->master_collection != nullptr) {
          recalc_flags = scene->master_collection->id.recalc | sync;
          if (replaced) {
            recalc_flags |= BKE_undo_tabs_restore_flags(scene->master_collection->id);
          }
          if (recalc_flags != 0) {
            DEG_id_tag_update_ex(bmain, &scene->master_collection->id, recalc_flags);
          }
        }
      }
    }
    FOREACH_MAIN_ID_END;

    FOREACH_MAIN_ID_BEGIN (bmain, id) {
      /* Clear temporary tag. */
      id->tag &= ~(ID_TAG_UNDO_OLD_ID_REUSED_UNCHANGED | ID_TAG_UNDO_OLD_ID_REUSED_NOUNDO |
                   ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE);

      /* We only start accumulating from this point, any tags set up to here
       * are already part of the current undo state. This is done in a second
       * loop because DEG_id_tag_update may set tags on other datablocks. */
      id->recalc_after_undo_push = 0;
      bNodeTree *nodetree = bke::node_tree_from_id(id);
      if (nodetree != nullptr) {
        nodetree->id.recalc_after_undo_push = 0;
      }
      if (id->id_type() == ID_SCE) {
        Scene *scene = id_cast<Scene *>(id);
        if (scene->master_collection != nullptr) {
          scene->master_collection->id.recalc_after_undo_push = 0;
        }
      }
    }
    FOREACH_MAIN_ID_END;
  }

  phases.mark("tag_ids");
  WM_event_add_notifier(C, NC_SCENE | ND_LAYER_CONTENT, CTX_data_scene(C));
}

static void memfile_undosys_step_free(UndoStep *us_p)
{
  /* To avoid unnecessary slow down, free backwards
   * (so we don't need to merge when clearing all). */
  MemFileUndoStep *us = reinterpret_cast<MemFileUndoStep *>(us_p);
  UndoStep *us_next_p = BKE_undosys_step_same_type_next(us_p);
  if (us_next_p) {
    MemFileUndoStep *us_next = reinterpret_cast<MemFileUndoStep *>(us_next_p);
    MemFile &next = us_next->data->memfile;
    const size_t before = next.size;
    BLO_memfile_merge(&us->data->memfile, &next);
    us_next->data->undo_size += next.size - before;
    us_next_p->data_size += next.size - before;
    if (UndoStep *prev = BKE_undosys_step_same_type_prev(us_p)) {
      memfile_future_flags_recompute(&reinterpret_cast<MemFileUndoStep *>(prev)->data->memfile,
                                     &next);
    }
  }
  else if (us_p->mixar_abandoned) {
    /* A mode stroke can replace the last memfile without writing a new one. */
    if (UndoStep *prev = BKE_undosys_step_same_type_prev(us_p)) {
      BLO_memfile_clear_future(&reinterpret_cast<MemFileUndoStep *>(prev)->data->memfile);
    }
  }

  BKE_memfile_undo_free(us->data);
}

/* Mixar per-tab undo: the conflict check reads a step's chunks (BKE_undo_tabs.hh). */
static const MemFile *memfile_undosys_step_memfile(const UndoStep *us_p)
{
  const MemFileUndoStep *us = reinterpret_cast<const MemFileUndoStep *>(us_p);
  return (us->data != nullptr) ? &us->data->memfile : nullptr;
}

void ED_memfile_undosys_type(UndoType *ut)
{
  BKE_undo_tabs_memfile_getter_set(memfile_undosys_step_memfile);
  ut->identifier = "GLOBAL_UNDO";
  ut->poll = memfile_undosys_poll;
  ut->step_encode = memfile_undosys_step_encode;
  ut->step_decode = memfile_undosys_step_decode;
  ut->step_free = memfile_undosys_step_free;

  ut->flags = 0;

  ut->step_size = sizeof(MemFileUndoStep);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Utilities
 * \{ */
bool ED_undosys_autosave_compatible(UndoStack *ustack)
{
  if (!ustack->step_active) {
    return false;
  }

  return ELEM(ustack->step_active->type, BKE_UNDOSYS_TYPE_MEMFILE, BKE_UNDOSYS_TYPE_IMAGE);
}

void ED_undosys_stack_memfile_id_changed_tag(UndoStack *ustack, ID *id)
{
  /* Sculpt explicitly invalidates chunk identity even without a push. */
  ustack->mixar_reuse_source = nullptr;
  UndoStep *us = ustack->step_active;
  if (id == nullptr || us == nullptr || us->type != BKE_UNDOSYS_TYPE_MEMFILE) {
    return;
  }

  MemFile *memfile = &(reinterpret_cast<MemFileUndoStep *>(us))->data->memfile;
  for (MemFileChunk &mem_chunk : memfile->chunks) {
    if (mem_chunk.id_session_uid == id->session_uid) {
      mem_chunk.is_identical_future = false;
      break;
    }
  }
}

/** \} */

}  // namespace blender
