/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "graph_patch.hh"
#include "graph_patch_passes.hh"

#include "BKE_mesh_types.hh"
#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"

namespace blender::deg::patch {

/* Main thread only. Read ahead through today's live lists. Old snapshot
 * addresses can already be invalid even before the first base is visited.
 * Each stage only warms fields used by the ordinary scalar capture. */
template<class Link> class ReadAhead {
  Link *head = nullptr;
  Link *cursor = nullptr;
  static constexpr int distance = 12;
  Object *pending[distance] = {};
  int pos = 0;

  static Object *get(Base &link)
  {
    return link.object;
  }
  static Object *get(CollectionObject &link)
  {
    return link.ob;
  }

  void advance(const Snapshot &s)
  {
    if (Object *ob = pending[(pos + 2) % distance]) {
      warm(ob->data);
      warm(ob->adt);
    }
    if (Object *ob = pending[(pos + 4) % distance]) {
      warm(ob->id.properties);
      warm(ob->mat);
      if (ob->type == OB_MESH && ob->data) {
        warm(&ob->data->session_uid);
        s.index.prefetch(ob->data);
        /* Object data is only interpreted as a Mesh after the type check. */
        if (ob->data->id_type() == ID_ME) {
          auto *mesh = id_cast<Mesh *>(ob->data);
          warm(&mesh->mat);
          warm(&mesh->texcomesh);
          warm(&mesh->totcol);
          warm(&mesh->runtime);
        }
      }
    }
    if (Object *ob = pending[(pos + 8) % distance]) {
      IDProperty *prop = ob->id.properties;
      if (prop && prop->type == IDP_GROUP)
        warm(prop->data.group.first());
      if (ob->type == OB_MESH && ob->data && ob->data->id_type() == ID_ME) {
        auto *mesh = id_cast<Mesh *>(ob->data);
        warm(mesh->mat);
        warm(mesh->adt);
        warm(mesh->id.properties);
        if (mesh->runtime)
          warm(&mesh->runtime->edit_mesh);
      }
    }
    Object *ob = head ? get(*head) : nullptr;
    pending[pos] = ob;
    pos = (pos + 1) % distance;
    if (!ob)
      return;
    head = head->next;
    warm(head);
    warm(ob);
    warm(&ob->id.session_uid);
    warm(&ob->adt);
    warm(&ob->data);
    warm(&ob->mat);
    warm(&ob->transflag);
    warm(&ob->constraints);
    warm(&ob->instance_collection);
    warm(&ob->light_linking);
    s.index.prefetch(ob);
  }

 public:
  void start(Link *first, const Snapshot &s)
  {
    cursor = head = first;
    for (int i = 0; i < distance && head; i++)
      advance(s);
  }

  void step(const Object *object, const Snapshot &s)
  {
    while (cursor) {
      const bool reached = get(*cursor) == object;
      cursor = cursor->next;
      advance(s);
      if (reached)
        break;
    }
  }
};

}  // namespace blender::deg::patch
