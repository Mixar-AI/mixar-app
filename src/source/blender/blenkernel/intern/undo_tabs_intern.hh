/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Mixar per-tab undo: what ``undo_tabs.cc``, ``undo_tabs_owner_map.cc`` and
 * ``undo_tabs_partial.cc`` share and nothing else needs.
 */

#include <cstdint>
#include <string>
#include <utility>

#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

namespace blender {

/* Size of allocations beyond the inline storage counted by sizeof. */
inline size_t undo_name_bytes(const std::string &name)
{
  return name.capacity() > std::string().capacity() ? name.capacity() + 1 : 0;
}

template<typename T, int64_t N> inline size_t undo_vector_bytes(const Vector<T, N> &items)
{
  return items.capacity() > N ? size_t(items.capacity()) * sizeof(T) : 0;
}

struct UndoOwnerMap {
  /* Account variable-sized values while building. Neither a cache hit nor
   * the memory limiter should have to visit the shared IDs again. */
  size_t nested_bytes = 0;
  /* Immutable once built. Steps, the live baseline and the topology cache hold
   * independent references. Undo and stack disposal run on the main thread. */
  int users = 1;
  uint32_t single_scene = 0;
  Map<uint32_t, uint32_t> owner;
  /** The tabs that reach each shared datablock (review 2026-09-30, finding 1:
   * sharing is judged per pressing tab, not across the document). */
  Map<uint32_t, Vector<uint32_t>> shared_by;
  /** Shared orphan UID and tab whose private data the orphan walk reached. */
  Set<std::pair<uint32_t, uint32_t>, 0> orphan_claims;
  /** Name of each LOCAL shared datablock, the ones a restore could change. */
  Map<uint32_t, std::string> shared_name;
  /** Its ID code (ID_OB, ID_MA, ...): a datablock gone from the live document has
   * no ID left to ask. */
  Map<uint32_t, short> shared_type;
  Vector<std::string> shared_names;
  int shared = 0;
  double build_ms = 0.0;
};

inline UndoOwnerMap *undo_tabs_owner_retain(UndoOwnerMap *map)
{
  map->users++;
  return map;
}

Span<ID *> undo_tabs_user_inventory();
bool undo_tabs_verified_libraries();
void undo_tabs_topology_clear();
void undo_tabs_forget_reader_output();
bool undo_tabs_live_matches(const UndoOwnerMap *map);

/** The local shared datablocks the tab itself reaches: the ones a restore of
 * this tab would change under another tab. A datablock two OTHER tabs share
 * is none of this tab's business. Returns the count; names up to eight. */
int undo_tabs_owner_map_shared_for_tab(const UndoOwnerMap *map, uint32_t tab, std::string *r_names);

}  // namespace blender
