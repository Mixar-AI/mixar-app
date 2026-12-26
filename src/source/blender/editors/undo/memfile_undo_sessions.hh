/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "BLI_utildefines.hh"

#include "BKE_editmesh.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"
#include "BKE_paint.hh"

namespace blender {

/* Encoding consumes the recalc accumulators even on an unrelated tab.
 * Latch mesh changes in the session before that happens. Only the editor
 * flush clears the latch, including when a stroke prevents conversion. */
static void memfile_prepare_flush(Main &main,
                                   const bool forced,
                                   const UndoOwnerMap *owners,
                                   const uint32_t tab)
{
  const bool flush_all = forced && main.is_memfile_undo_flush_needed;
  int dirty_meshes = 0;
  for (Object &ob : main.objects) {
    if (!ob.data || !(ob.mode & (OB_MODE_EDIT | OB_MODE_SCULPT))) {
      continue;
    }
    const bool mesh = ob.type == OB_MESH;
    const bool changed = mesh && BKE_undo_tabs_mesh_pending(ob);
    const uint32_t owner = BKE_undo_owner_map_lookup(owners, ob.id.session_uid);
    const bool local = tab == UNDO_TAB_DOCUMENT || ELEM(owner, tab, UNDO_TAB_DOCUMENT, UNDO_TAB_SHARED);
    bool pending = false;
    if (ob.mode & OB_MODE_EDIT) {
      char *dirty = BKE_object_data_editmode_flush_ptr_get(ob.data);
      if (dirty && (changed || flush_all || (forced && !mesh))) {
        *dirty = 1;
      }
      pending = !dirty || *dirty;
    }
    else if (SculptSession *ss = ob.runtime->sculpt_session) {
      /* Ordinary direct sculpt writes the mesh ID itself. When neither
       * conversion has storage and no stroke or flush is pending, encoding
       * that ID completes the flush. Synthesizing a geometry tag here would
       * replay mode entry on the first unrelated transform undo. */
      if (!forced && local && !main.is_memfile_undo_flush_needed && !ss->needs_flush_to_id &&
          !ss->cache && !ss->bm && !ss->multires_modifier)
      {
        continue;
      }
      ss->needs_flush_to_id |= changed || flush_all;
      pending = ss->needs_flush_to_id;
    }
    dirty_meshes += mesh && pending;
    if (pending && (forced || mesh)) {
      /* Commit mode-entry tags on the owning tab's ordinary push too.
       * Otherwise they would block every later bystander walk. A foreign
       * encode can leave the latch set until the next local checkpoint. */
      main.is_memfile_undo_flush_needed |= forced || local;
    }
  }
  if (forced && UndoProfile::enabled()) {
    std::fprintf(stderr, "UNDO_PROFILE dirty_meshes=%d\n", dirty_meshes);
  }
}

/* Verification only. Compare live runtime identity across publication,
 * including storage that has no representation in the undo stream. */
class UndoSessionCheck {
  struct Session {
    const Object *object;
    const ID *data;
    uint32_t mode;
    const bPose *pose;
    const BMesh *edit;
    const SculptSession *sculpt;
    const void *tree, *dynamic, *log;
    bool operator==(const Session &) const = default;
  };
  Map<uint32_t, Session> sessions;
  bContext *context;

  static Session capture(Object &ob)
  {
    const auto *ss = ob.runtime->sculpt_session;
    return {&ob,
            ob.data,
            uint32_t(ob.mode),
            ob.pose,
            ob.type == OB_MESH && (ob.mode & OB_MODE_EDIT) ? BKE_editmesh_bmesh_get(&ob) : nullptr,
            ss,
            ss ? ss->pbvh.get() : nullptr,
            ss ? ss->bm : nullptr,
            ss ? ss->bm_log : nullptr};
  }

 public:
  explicit UndoSessionCheck(bContext *C) : context(C) {}
  void begin(Main &main)
  {
    const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
    if (verify && STREQ(verify, "1")) {
      for (Object &ob : main.objects) {
        if (ob.mode != OB_MODE_OBJECT && BKE_undo_tabs_mode_preserved(ob.id)) {
          sessions.add_new(ob.id.session_uid, capture(ob));
        }
      }
    }
  }
  void cancel()
  {
    sessions.clear();
  }
  ~UndoSessionCheck()
  {
    if (sessions.is_empty()) {
      return;
    }
    int matched = 0;
    for (Object &ob : CTX_data_main(context)->objects) {
      if (const Session *session = sessions.lookup_ptr(ob.id.session_uid)) {
        matched += *session == capture(ob);
      }
    }
    std::fprintf(stderr,
                 "UNDO_SESSIONS result=%s matched=%d\n",
                 matched == sessions.size() ? "ok" : "mismatch",
                 matched);
  }
};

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

}  // namespace blender
