/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <vector>

namespace blender {

/* One synchronous projection after pre-handlers. Nothing here belongs to
 * the topology cache or a step. Never follow an address from a memfile. */
struct UndoWalkIDs {
  struct Entry {
    uint32_t uid;
    ID *id;
  };
  std::vector<Entry> entries;
  /* In writer order, including never-undo brushes in the linked projection. */
  Vector<ID *> writer_ids, linked_ids, never_undo;
  /* Archive members have full ID headers, including directional tags. */
  struct Packed {
    ID *id;
    unsigned int recalc, up_to;
  };
  Vector<Packed> packed;
  bool mode = false;
};

}  // namespace blender
