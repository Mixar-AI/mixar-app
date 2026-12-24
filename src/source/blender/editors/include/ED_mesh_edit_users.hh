/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_listbase_iterator.hh"
#include "BLI_map.hh"
#include "BLI_vector.hh"
#include "BKE_main.hh"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"

namespace blender {
/* Enter needs to know which meshes require key indices. Exit needs exactly the
 * same users for remapping. Neither transition changes parent or hook links. */
class MeshEditUsers {
  Map<ID *, Vector<Object *, 1>> users_;
  bool built_ = false;

 public:
  void record(Object &ob)
  {
    if (ob.type == OB_ARMATURE && ob.data) {
      users_.lookup_or_add_default(ob.data).append(&ob);
    }
    ID *parent_data = nullptr;
    if (ob.parent && ob.parent->type == OB_MESH && ELEM(ob.partype, PARVERT1, PARVERT3)) {
      parent_data = ob.parent->data;
      users_.lookup_or_add_default(parent_data).append(&ob);
    }
    if (ob.type == OB_MESH && ob.data != parent_data) {
      for (const ModifierData &md : ob.modifiers) {
        if (md.type == eModifierType_Hook) {
          users_.lookup_or_add_default(ob.data).append(&ob);
          break;
        }
      }
    }
  }

  void added(Object &ob)
  {
    if (built_) {
      record(ob);
    }
  }

  Span<Object *> get(Main &main, ID *mesh)
  {
    if (!built_) {
      for (Object &ob : main.objects) {
        record(ob);
      }
      built_ = true;
    }
    const auto *users = users_.lookup_ptr(mesh);
    return users ? users->as_span() : Span<Object *>();
  }
};

}  // namespace blender
