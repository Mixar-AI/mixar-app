/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "undo_tabs_delta.hh"
#include "undo_tabs_walk_ids.hh"

namespace blender {
struct Base;

/* A completed walk can reconstruct the same partition in a fresh allocation.
 * Collapse only equal partitions without shared/conflict metadata.
 * Keep the separate live topology check across pre-handlers. */
inline bool undo_tabs_same_partition(const UndoOwnerMap *a, const UndoOwnerMap *b)
{
  return a == b || (a && b && a->single_scene == b->single_scene && !a->shared && !b->shared &&
                    a->owner == b->owner);
}

/* A cursor, push or previous walk only identifies a comparison dictionary.
 * Re-encode live data and validate the link projection after pre-handlers.
 * For two different maps check ownership
 * and the original address on both sides of the edit for each candidate.
 * Never cross a mode step or full barrier. */
struct UndoTabReuse {
  struct Runs {
    const MemFileChunk *source, *target;
  };
  UndoWalkIDs walk;
  Vector<ID *> user_inventory;

  void prepare_user_inventory(bool stable)
  {
    if (stable && (libraries_verified ? !library_ids.is_empty() : walk.linked_ids.is_empty())) {
      user_inventory = std::move(walk.writer_ids);
      if (libraries_verified) {
        for (ID *id : library_ids) {
          user_inventory.append(id);
        }
      }
    }
  }

  Vector<ID *> batch;
  /* Library IDs and links are never local candidates, but both UID and
   * file-address lookup must resolve them during a local batch. */
  Vector<ID *> library_ids;
  /* Only addresses from the current Main, never from BHead.old. The
   * sparse remainder also includes UI and every candidate for removal. */
  std::vector<ID *> batch_dense;
  Map<uint32_t, Runs> changed;
  Set<uint32_t> witnessed, leaf_only, relocated_moves;
  const char *declined = "reuse disabled";
  const UndoOwnerMap *source_map = nullptr;
  const UndoOwnerMap *live_map = nullptr;
  const MemFile *from = nullptr, *to = nullptr;
  struct Membership {
    undo_tabs::RunIndex<MemFileChunk> a, b;
    /* Only needed when a collision prevents a file-wide witness. */
    std::unique_ptr<undo_tabs::RunIndex<MemFileChunk>> previous;
    bool rebound = false;
  };
  std::unique_ptr<Membership> membership;
  /* A complete live comparison can authorize a move with selection.
   * Never give its local address map to the structural reader. */
  bool relocated = false;
  const char *move_only = nullptr;
  uint64_t source_serial = 0, target_serial = 0;
  bool brush = false, observe = false, local_reader = false;
  size_t scene_capacity = 0;
  bool adjacent = false;
  Set<uint32_t> equal_ids, clean_meshes;
  /* Reader-only tag witnesses. Preserve the original exception set even
   * when canonicalization later removes an entry from changed. */
  Set<uint32_t> checked_runs;
  bool deferred_equal = false;
  Vector<Base *> toggles;
  Base *active_base = nullptr;
  Set<uint32_t> selected;
  bool empty_library = false;
  Vector<UndoWalkIDs::Recalc> embedded_tags;
  Set<uint32_t> transforms;
  bool aligned = false;
  /* Only live addresses discovered after pre-handlers. A protected
   * owner must survive even if a batch later falls back to the reader. */
  Vector<ID *> session_ids;
  Set<uint32_t> mode_reload;
  bool mode_blocked = false;
  const MemFile *dictionary = nullptr;
  bool libraries_verified = false;
  bool ready = false;
  int reused = 0;
  Set<short> profiled_refusals;

  /* The live writer and topology walk have established membership and
   * enumerated every difference. Only the changed runs need field proofs.
   * Preserve Main order for property, selection and structure planning. */
  void narrow(uint32_t tab, int owned)
  {
    const char *policy = std::getenv("MIXAR_UNDO_SPARSE_PLAN");
    if (!adjacent || !aligned || membership || move_only ||
        (!walk.linked_ids.is_empty() && (!libraries_verified || library_ids.is_empty())) ||
        walk.offsets.empty() || changed.is_empty() || changed.size() > 128 ||
        live_map->single_scene != tab || live_map->shared || owned < int(changed.size()) ||
        (policy && !std::strcmp(policy, "0")))
    {
      return;
    }
    /* The library comparison has already removed all placeholders.
     * The sparse count covers the same local population as the dense walk. */
    for (ID *id : library_ids) {
      owned -= BKE_undo_owner_map_lookup(live_map, id->session_uid) == tab;
    }
    if (owned < int(changed.size())) {
      return;
    }
    std::vector<uint32_t> indices;
    for (const auto item : changed.items()) {
      const uint32_t uid = item.key;
      if (uid >= walk.offsets.size()) {
        return;
      }
      const uint32_t i = walk.offsets[uid];
      if (i >= walk.entries.size() || walk.entries[i].uid != uid ||
          BKE_undo_owner_map_lookup(live_map, uid) != tab)
      {
        return;
      }
      indices.push_back(i);
    }
    std::sort(indices.begin(), indices.end());
    const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
    if (verify && !std::strcmp(verify, "1")) {
      std::vector<uint32_t> reference;
      int count = 0;
      for (size_t i = 0; i < walk.entries.size(); ++i) {
        const uint32_t uid = walk.entries[i].uid;
        if (BKE_undo_owner_map_lookup(live_map, uid) == tab) {
          ++count;
          if (changed.contains(uid)) {
            reference.push_back(uint32_t(i));
          }
        }
      }
      const bool ok = reference == indices && count == owned;
      std::fprintf(stderr, "UNDO_SPARSE_PLAN result=%s\n", ok ? "ok" : "mismatch");
      if (!ok) {
        return;
      }
    }
    for (uint32_t i : indices) {
      walk.delta.push_back(walk.entries[i]);
    }
    walk.untouched = owned - int(indices.size());
  }

  bool patches_object(uint32_t uid) const
  {
    return relocated ? transforms.contains(uid) || selected.contains(uid) :
                       relocated_moves.contains(uid);
  }

  void start_batch_index()
  {
    batch = std::move(walk.never_undo);
    for (ID *id : library_ids) {
      batch.append(id);
    }
    library_ids = {};
    batch_dense.assign(walk.entries.size() * 2, nullptr);
  }

  void index_live(uint32_t uid, ID *id)
  {
    if (uid && uid < batch_dense.size() && (!membership || membership->b.find(uid))) {
      batch_dense[uid] = id;
    }
    else {
      batch.append(id);
    }
  }

  void prepare(const UndoStack &stack,
               const UndoStep *target,
               const UndoOwnerMap *live,
               const uint32_t tab,
               const UndoTabsMemfileGetFn get,
               const UndoOwnerMap *validated_target = nullptr)
  {
    const UndoStep *source = stack.mixar_reuse_source;
    if (!source || !get || !target || source == target) {
      declined = "no source";
      return;
    }
    if (stack.mixar_reuse_tab && stack.mixar_reuse_tab != tab) {
      declined = "different source tab";
      return;
    }
    source_map = source->mixar_owners;
    live_map = live;
    const bool source_matches = undo_tabs_same_partition(source_map, live);
    if (!source_map || !target->mixar_owners || (!stack.mixar_reuse_tab && !source_matches)) {
      declined = "unverified source";
      return;
    }
    /* Check each barrier, but certify single-scene membership directly
     * against live DNA. Intermediate populations can differ. */
    const bool single = live && live->single_scene == tab && source_map->single_scene == tab &&
                        target->mixar_owners->single_scene == tab;
    int endpoints = 0;
    bool consecutive = true;
    for (const UndoStep &step : stack.steps) {
      if (endpoints && step.mixar_mode_barrier) {
        declined = "mode or barrier";
        return;
      }
      if (&step == source || &step == target) {
        endpoints++;
      }
      if (!endpoints) {
        continue;
      }
      if (!step.use_old_bmain_data || step.type != BKE_UNDOSYS_TYPE_MEMFILE) {
        declined = "mode or barrier";
        return;
      }
      if (endpoints == 2) {
        break;
      }
      if (&step != source && &step != target) {
        consecutive = false;
      }
      if (!step.skip && !(single && step.mixar_owners && step.mixar_owners->single_scene == tab) &&
          !undo_tabs_same_partition(step.mixar_owners, source_map) &&
          !undo_tabs_same_partition(step.mixar_owners, target->mixar_owners))
      {
        declined = "intermediate owners";
        return;
      }
    }
    if (endpoints != 2 || !(from = get(source)) || !(to = get(target)) || !from->chunks.first() ||
        !to->chunks.first())
    {
      declined = "missing memfile";
      return;
    }
    aligned = source_matches &&
              (validated_target ? validated_target == live :
                                  undo_tabs_same_partition(target->mixar_owners, live));
    adjacent = single && consecutive;
    source_serial = source->mixar_serial;
    target_serial = target->mixar_serial;
    dictionary = from;
    declined = "live capture required";
  }

  /* The dictionary is just a source of immutable buffers. A walk cannot
   * authorize even reader reuse until it has compared an actual live encode. */
  void compare_live(const MemFile &probe, const uint32_t tab)
  {
    if (!dictionary || !probe.chunks.first()) {
      return;
    }
    from = &probe;
    const auto owned = [&](uint32_t uid) {
      return uid && BKE_undo_owner_map_lookup(live_map, uid) == tab;
    };
    bool moved_address = false;
    const auto record = [&](uint32_t uid, const MemFileChunk *a, const MemFileChunk *b) {
      if (owned(uid)) {
        /* A rebuilt partition alone cannot rule out a UID moving to
         * another address. An identical first buffer proves the same old
         * address. Check the BHead explicitly on a changed first buffer. */
        if (a->buf != b->buf && (!a->buf || !b->buf || a->size < 16 || b->size < 16 ||
                                 memcmp(a->buf + 8, b->buf + 8, 8)))
        {
          moved_address = true;
        }
        changed.add(uid, Runs{a, b});
      }
    };
    if (aligned &&
        undo_tabs::collect_delta(from->chunks.first(), to->chunks.first(), record, owned))
    {
      if (!moved_address) {
        ready = true;
        declined = nullptr;
        return;
      }
      /* A resurrected ID may be at a new address. Check both address spaces
       * before accepting a move or letting the indexed reader reuse it. */
      aligned = false;
    }
    /* Only the aligned walk can skip paired pages. A partial address
     * index cannot prove membership or detect address reuse. */
    if (from->pages || to->pages) {
      declined = "paged membership";
      return;
    }
    membership = std::make_unique<Membership>();
    auto &a = membership->a;
    auto &b = membership->b;
    const size_t capacity = aligned ? 0 : walk.entries.size() * 2;
    ready = a.build(from->chunks.first(), capacity) && b.build(to->chunks.first(), capacity);
    if (ready && !a.compatible(b)) {
      /* A different ID at an old address disqualifies that ID and every
       * reference to it. Only the native reader with an audited, exhaustive
       * link projection may retain unrelated survivors in this case. */
      membership->rebound = true;
      ready = !aligned && live_map->single_scene == tab && !walk.entries.empty();
    }
    declined = ready         ? "membership" :
               moved_address ? "changed ID address" :
                               "invalid runs or address reuse";
    if (!ready || !aligned) {
      return;
    }
    /* Same partition, different order. Use the index only for this comparison. */
    for (const auto item : a.runs.items()) {
      if (owned(item.key) && !a.equal_run(b, item.key)) {
        const auto *other = b.runs.lookup_default(item.key, nullptr);
        if (!other) {
          ready = false;
          declined = "missing target run";
          return;
        }
        record(item.key, item.value, other);
      }
    }
    for (const auto item : b.runs.items()) {
      if (owned(item.key) && !a.runs.contains(item.key)) {
        ready = false;
        declined = "missing source run";
        return;
      }
    }
    if (moved_address) {
      declined = "membership";
      return;
    }
    membership.reset();
  }

  bool try_reuse(const ID &id,
                 const UndoOwnerMap *owners,
                 const uint32_t tab,
                 bool metadata_only = false,
                 bool references_proven = false)
  {
    if (!can_reuse(id, owners, tab, metadata_only, references_proven)) {
      return false;
    }
    reused++;
    return true;
  }

  bool can_reuse(const ID &id,
                 const UndoOwnerMap *owners,
                 const uint32_t tab,
                 bool metadata_only = false,
                 bool references_proven = false) const
  {
    if ((!ready && !local_reader) || (membership && membership->rebound && !references_proven) ||
        (!metadata_only && id.recalc_after_undo_push) || ID_IS_LINKED(&id) ||
        id.id_type() == ID_LI || id.id_type() == ID_SCE ||
        (!metadata_only && changed.contains(id.session_uid)) ||
        BKE_undo_owner_map_lookup(owners, id.session_uid) != tab)
    {
      return false;
    }
    if (membership &&
        (BKE_undo_owner_map_lookup(source_map, id.session_uid) != tab ||
         BKE_undo_owner_map_lookup(live_map, id.session_uid) != tab ||
         !membership->a.matches(id) || !membership->b.matches(id) ||
         (!metadata_only && !membership->a.equal_run(membership->b, id.session_uid))))
    {
      return false;
    }
    return true;
  }
};

}  // namespace blender
