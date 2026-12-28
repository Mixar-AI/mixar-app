/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once
namespace blender {
struct UndoTreeRecalc {
  ID *live = nullptr;
  unsigned int recalc = 0, up_to = 0;
};
constexpr int BLO_CODE_DATA = 25;
struct UndoProfile {
  void mark(const char *) {}
  static bool enabled()
  {
    return true;
  }
};
struct UndoTopology {
  static bool plain_links(ID *id, auto emit)
  {
    if (id->type == ID_OB) {
      auto &ob = *reinterpret_cast<Object *>(id);
      emit(ob.data);
      emit(ob.parent);
      for (int i = 0; i < ob.totcol; ++i) {
        emit(ob.mat[i]);
      }
    }
    if (id->type == ID_ME) {
      auto &mesh = *reinterpret_cast<Mesh *>(id);
      emit(mesh.key);
      for (int i = 0; i < mesh.totcol; ++i) {
        emit(mesh.mat[i]);
      }
    }
    return id->type == ID_OB || id->type == ID_ME;
  }
};
struct LibraryIDLinkCallbackData {
  ID **id_pointer;
  int cb_flag;
  ID *self_id = nullptr;
};
constexpr int IDWALK_CB_OVERRIDE_LIBRARY_HIERARCHY_ROOT = 32;
constexpr int IDWALK_CB_EMBEDDED = 4, IDWALK_CB_LOOPBACK = 8, IDWALK_INCLUDE_UI = 16;
constexpr int IDWALK_RET_NOP = 0, IDWALK_RET_STOP_ITER = 1, IDWALK_READONLY = 2;
ID *external = nullptr;
void BKE_library_foreach_ID_link(Main *, ID *owner, auto callback, void *, int)
{
  ID child{888888};
  ID *private_id = &child;
  LibraryIDLinkCallbackData embedded{
      &private_id, owner->type == ID_GR ? IDWALK_CB_LOOPBACK : IDWALK_CB_EMBEDDED};
  assert(callback(&embedded) == IDWALK_RET_NOP);
  if (test_tree) {
    auto visit = [&](ID **slot, int flags) {
      LibraryIDLinkCallbackData edge{slot, flags, &test_tree->id};
      return callback(&edge) != IDWALK_RET_NOP;
    };
    if (visit(&test_tree->owner_id, IDWALK_CB_LOOPBACK)) {
      return;
    }
    for (bNode &node : test_tree->nodes) {
      if (visit(&node.reference, 0) || visit(&node.cached_tree, IDWALK_CB_LOOPBACK)) {
        return;
      }
    }
  }
  LibraryIDLinkCallbackData link{&external, 0};
  callback(&link);
}
bool BKE_undo_tabs_partial_try_reuse(ID &, const ID &, bool &, UndoTreeRecalc * = nullptr,
                                     const char * = nullptr, const char ** = nullptr);
#include "undo_tabs_reader.hh"
}  // namespace blender
