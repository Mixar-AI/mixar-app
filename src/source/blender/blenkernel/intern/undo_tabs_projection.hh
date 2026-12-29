/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Inside namespace blender. An operation-local copy of the ordinary trace
 * for simple, local objects and meshes. No generic callback runs on a worker.
 * A refusal falls through to the original iterator for that ID. */
struct UndoPlainTrace {
  ID *id;
  uint32_t uid, type, targets[4];
  int count = -1;
  uint32_t edit = 0;
  bool mode = false;

  template<typename Topology>
  static UndoPlainTrace read(ID *id, bool editing)
  {
    UndoPlainTrace row{};
    row.id = id;
    row.uid = id->session_uid;
    row.type = uint32_t(id->id_type());
    if ((row.type != ID_ME && row.type != ID_OB) || !row.uid || ID_IS_LINKED(id) ||
        (id->flag & ID_FLAG_EMBEDDED_DATA) || id->asset_data)
    {
      return row;
    }
    int n = 0;
    bool ok = Topology::plain_links(id, [&](const void *ptr) {
      auto *target = static_cast<const ID *>(ptr);
      if (!target || (target->flag & ID_FLAG_EMBEDDED_DATA)) {
        return;
      }
      if (n >= 4 || !target->session_uid || (target->tag & ID_TAG_NO_MAIN)) {
        n = 5;
        return;
      }
      row.targets[n++] = target->session_uid;
    });
    if (ok && n <= 4) {
      row.count = n;
      if (row.type == ID_OB) {
        const auto *ob = reinterpret_cast<const Object *>(id);
        row.mode = ob->mode != OB_MODE_OBJECT;
        if (editing && ob->data && BKE_object_is_in_editmode(ob)) {
          row.edit = ob->data->session_uid;
        }
      }
    }
    return row;
  }

  bool operator==(const UndoPlainTrace &) const = default;
};
