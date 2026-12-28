/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once
#include <memory>
#include "undo_tabs_delta.hh"

namespace blender::undo_tabs {

/* Consecutive reader walks' DATA relocations. Only compare integers,
 * never convert a token back into an address. A live field is reached via
 * its current owner, and the two snapshots must still agree on its old key.
 * Never use these bindings for ID addresses or to resolve ID links. */
struct Bindings {
  struct Entry {
    uint32_t uid;
    uint64_t key, address;
  };
  Map<uint32_t, Map<uint64_t, uint64_t>> entries;
  Vector<Entry> pending;
  int64_t count = 0;

  void put(uint32_t uid, uint64_t key, uint64_t address)
  {
    if (!entries.contains(uid)) {
      entries.add_new(uid, Map<uint64_t, uint64_t>());
    }
    auto &keys = *entries.lookup_ptr(uid);
    count += !keys.contains(key);
    keys.add_overwrite(key, address);
  }

  /* Stage keys until the reader commits. Invalidate whole owner buckets,
   * without walking the allocations of any surviving owner. */
  void start_reader()
  {
    preserve = {};
    pending = {};
    capture = true;
  }

  void finish_reader(bool success, const Set<uint32_t> &replaced)
  {
    if (!capture) {
      return;
    }
    if (success) {
      for (const uint32_t uid : replaced) {
        if (const auto *keys = entries.lookup_ptr(uid)) {
          count -= keys->size();
          entries.remove(uid);
        }
      }
      for (const Entry &entry : pending) {
        if (count < 65536 && replaced.contains(entry.uid)) {
          put(entry.uid, entry.key, entry.address);
        }
      }
    }
    pending = {};
    capture = false;
  }

  /* A capture owns all its bytes and array pins. Only a pointer into
   * that capture travels with a UID, never a borrowed history header. */
  struct Witness {
    std::shared_ptr<MemFile> file;
    const MemFileChunk *post;
  };
  Map<uint32_t, Witness> after;

  void retain(const Set<uint32_t> &verified,
              const Set<uint32_t> &leaves,
              const Set<uint32_t> &moves = {})
  {
    /* All sets are disjoint subsets of after. The common walk drops none. */
    if (size_t(after.size()) ==
        size_t(verified.size()) + size_t(leaves.size()) + size_t(moves.size())) {
      return;
    }
    Map<uint32_t, Witness> kept;
    for (const auto &item : after.items()) {
      if (verified.contains(item.key) || leaves.contains(item.key) || moves.contains(item.key)) {
        kept.add(item.key, item.value);
      }
    }
    after = std::move(kept);
  }

  void merge(const std::shared_ptr<MemFile> &file, int64_t ids)
  {
    /* Bound the union, including batches retained by a single survivor.
     * Eviction loses only an optimization. Prefer the latest capture. */
    constexpr size_t limit = 8u << 20;
    if (!file || file->size > limit || ids > 2048) {
      return;
    }
    size_t bytes = file->size;
    Set<const MemFile *> counted;
    for (const auto &entry : after.values()) {
      if (counted.add(entry.file.get())) {
        bytes += entry.file->size;
      }
    }
    if (bytes > limit || after.size() + ids > 2048) {
      after = {};
    }
    uint32_t last = 0;
    for (const auto &chunk : file->chunks) {
      if (chunk.id_session_uid && chunk.id_session_uid != last) {
        last = chunk.id_session_uid;
        after.add_overwrite(last, Witness{file, &chunk});
      }
    }
  }

  HistoryRuns<MemFileChunk> history;
  uint64_t serial = 0;
  struct Preserve {
    uint64_t from = 0, to = 0;
    std::shared_ptr<MemFile> scene;
  } preserve;
  uint64_t dropped_library = 0;
  uint32_t scene = 0;
  bool capture = false;

  /* A projected run already uses current writer keys. A previous read may
   * have used the same integer for a different allocation. Never translate
   * a projected key twice, or consult this mode outside its owner plan. */
  uint32_t direct_uid = 0;
  struct DirectKeys {
    Bindings &map;
    uint32_t previous;
    DirectKeys(Bindings &map, uint32_t uid) : map(map), previous(map.direct_uid)
    {
      map.direct_uid = uid;
    }
    ~DirectKeys() { map.direct_uid = previous; }
  };

  bool matches(uint32_t uid, uint64_t key, uint64_t live) const
  {
    if (uid && uid != direct_uid && key && !entries.is_empty()) {
      if (const auto *keys = entries.lookup_ptr(uid)) {
        if (const auto *address = keys->lookup_ptr(key)) {
          return *address == live;
        }
      }
    }
    return key == live;
  }

  bool scene_key(uint64_t key, const void *pointer) const
  {
    return matches(scene, key, uint64_t(pointer));
  }
};
static Bindings bindings;

}  // namespace blender::undo_tabs

namespace blender {
void BKE_undo_tabs_record_data_address(uint32_t uid, uint64_t key, uint64_t address)
{
  auto &map = undo_tabs::bindings;
  if (map.capture && map.pending.size() < 65536) {
    map.pending.append({uid, key, address});
  }
}
}  // namespace blender
