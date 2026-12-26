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
#include "BLI_map.hh"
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
#include "BKE_undo_sample.hh"

#include "../depsgraph/DEG_depsgraph.hh"

#include "WM_api.hh"
#include "WM_stall_monitor.hh"
#include "WM_types.hh"

#include "ED_mesh.hh"
#include "ED_outliner_restore.hh"
#include "ED_object.hh"
#include "ED_render.hh"
#include "ED_undo.hh"
#include "ED_util.hh"

#include "../blenloader/BLO_undofile.hh"

#include "undo_intern.hh"
#include "memfile_undo_sessions.hh"
#include "memfile_verify_links.hh"
#include "ED_mixar_undo.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Implements ED Undo System
 * \{ */

struct MemFileUndoStep {
  UndoStep step;
  MemFileUndoData *data;
  bool spliced;
  bool forced;
  UndoLinkCheck *links;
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

  MemFileUndoStep *us_prev = reinterpret_cast<MemFileUndoStep *>(
      BKE_undosys_step_find_by_type(ustack, BKE_UNDOSYS_TYPE_MEMFILE));
  us->forced = undo_forced_checkpoint;
  memfile_prepare_flush(*bmain,
                         us->forced,
                         us_prev ? us_prev->step.mixar_owners : nullptr,
                         C ? BKE_undo_tabs_push_tab(C) : UNDO_TAB_DOCUMENT);
  if (bmain->is_memfile_undo_flush_needed) {
    Mixar_StallScope scope("undo", "Blender edit flush");
    ED_editors_flush_edits_ex(bmain, true);
  }

  if (UndoLinkCheck::enabled()) {
    us->links = MEM_new<UndoLinkCheck>(__func__, *bmain);
  }
  {
    Mixar_StallScope scope("undo", "memfile encode");
    us->data = BKE_memfile_undo_encode(bmain, us_prev ? us_prev->data : nullptr);
  }
  if (us->data->memfile.chunks.is_empty()) {
    MEM_SAFE_DELETE(us->links);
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

/**
 * A partial restore frees the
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
    /* A shared edit mesh can also be reached through an object-mode user. */
    if (BKE_undo_tabs_mode_preserved(ob.id) ||
        (ob.data && BKE_undo_tabs_mode_preserved(*ob.data)))
    {
      kept += bool(ob.mode & (OB_MODE_EDIT | OB_MODE_SCULPT));
      continue;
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
  UndoSessionCheck sessions(C);
  auto *links = reinterpret_cast<MemFileUndoStep *>(us_p)->links;
  const char *inject = std::getenv("MIXAR_UNDO_FAIL_DECODE");
  const bool failing = inject && STREQ(inject, "1");
  if (use_old_bmain_data && !failing && BKE_undo_tabs_partial_tab() != UNDO_TAB_DOCUMENT) {
    ED_preview_kill_jobs_for_undo(CTX_wm_manager(C), bmain);
    Mixar_StallScope scope("undo", "translation proof");
    BKE_undo_tabs_verify_live(bmain, us_p);
    sessions.begin(*bmain);
    phases.mark("live_capture");
    bool stable_rows = false;
    if (BKE_undo_tabs_try_translation(bmain, us_p, undo_direction == STEP_UNDO, &stable_rows)) {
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
      if (links) {
        links->check(*bmain);
      }
      memfile_mark_applied(us_p);
      WM_event_add_notifier(
          C, NC_SCENE | ND_LAYER_CONTENT | (stable_rows ? NS_LAYER_VALUES : 0), CTX_data_scene(C));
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
    else {
      /* All batch exits, including failures before staging, converge here.
       * The full reader strips Edit on restored owners. Tear down the
       * corresponding runtime data before it can reuse any ID. */
      BKE_undo_tabs_batch_cancel();
      sessions.cancel();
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
    /* A replacement Main starts clean. Preserve the obligation to flush
     * retained sessions at the next encode, including those in other tabs. */
    bmain->is_memfile_undo_flush_needed = true;
  }
  /* Edit is stripped from object DNA. Use the existing tab mode map only
   * for checkpoints whose edit data was committed before encoding. */
  if (!us_p->mixar_live_batch && us->forced) {
    for (Object &ob : bmain->objects) {
      if (ob.data && !(ob.mode & OB_MODE_EDIT) &&
          BKE_undo_tabs_step_edit(us_p, ob.id.session_uid) &&
          BKE_undo_tabs_partial_decide(ob.id.session_uid, true) == UndoPartialDecision::Restore)
      {
        ed::object::editmode_enter_ex(bmain, CTX_data_scene(C), &ob, ed::object::EM_NO_CONTEXT);
      }
    }
  }
  ED_editors_init_for_undo(bmain);

  /* Preserve interrupted previews across Main replacement. */
  bmain->need_preview_render_restart |= need_preview_render_restart;

  if (use_old_bmain_data) {
    Mixar_StallScope scope("undo", "graph restore and tag");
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
      const auto policy = reread && BKE_undo_tabs_partial_active() ?
                              BKE_undo_tabs_reread_tags(*id) :
                              UndoRereadTags::Directional;
      if (policy == UndoRereadTags::IdenticalMesh) {
        /* The reader added sync solely because it swapped the original.
         * Mesh copy-on-eval flushes geometry to every user. Remove only
         * that synthetic bit before relations replay original tags. */
        id->recalc &= ~ID_RECALC_SYNC_TO_EVAL;
        continue;
      }
      const bool replaced = reread && policy == UndoRereadTags::Components;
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

  if (links) {
    links->check(*bmain);
  }
  phases.mark("tag_ids");
  WM_event_add_notifier(C, NC_SCENE | ND_LAYER_CONTENT, CTX_data_scene(C));
}

/* Mixar per-tab undo: the conflict check reads a step's chunks (BKE_undo_tabs.hh). */
static const MemFile *memfile_undosys_step_memfile(const UndoStep *us_p)
{
  MemFile *file = const_cast<MemFile *>(memfile_compact(us_p));
  BLO_memfile_expand(file);
  return file;
}

void ED_memfile_undosys_type(UndoType *ut)
{
  BKE_undo_tabs_memfile_getter_set(memfile_undosys_step_memfile, memfile_compact);
  ut->identifier = "GLOBAL_UNDO";
  ut->poll = memfile_undosys_poll;
  ut->step_encode = memfile_undosys_step_encode;
  ut->step_decode = memfile_undosys_step_decode;
  ut->step_free = [](UndoStep *step) {
    MEM_SAFE_DELETE(reinterpret_cast<MemFileUndoStep *>(step)->links);
    memfile_undosys_step_free(step);
  };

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
  BLO_memfile_expand(memfile);
  for (MemFileChunk &mem_chunk : memfile->chunks) {
    if (mem_chunk.id_session_uid == id->session_uid) {
      mem_chunk.is_identical_future = false;
      break;
    }
  }
}

/** \} */

}  // namespace blender
