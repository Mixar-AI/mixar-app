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
struct Scene;
struct ViewLayer;

/* A completed walk can reconstruct the same partition in a fresh allocation.
 * A shared sentinel alone does not identify the participating tabs.
 * Keep the separate live topology check across pre-handlers. */
inline bool undo_tabs_same_partition(const UndoOwnerMap *a, const UndoOwnerMap *b)
{
  return a == b || (a && b && a->single_scene == b->single_scene && a->shared == b->shared &&
                    a->owner == b->owner && a->shared_by == b->shared_by &&
                    a->orphan_claims == b->orphan_claims &&
                    a->shared_name == b->shared_name && a->shared_type == b->shared_type);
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
  /* A private comparison cannot edit the probe or either history step.
   * The value planner borrows its target bytes through publication. */
  struct Projection {
    std::vector<char> live, saved;
    MemFileChunk a{}, b{};

    Runs pair(uint32_t uid)
    {
      a.buf = live.data();
      b.buf = saved.data();
      a.size = live.size();
      b.size = saved.size();
      a.id_session_uid = b.id_session_uid = uid;
      return {&a, &b};
    }
  };
  std::vector<std::unique_ptr<Projection>> projections;
  struct Preview {
    uint32_t uid;
    ID *owner;
    char *dst;
    std::vector<char> bytes;
  };
  std::vector<Preview> previews;
  Set<uint32_t> projected;
  size_t projected_bytes = 0;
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
  bool adjacent = false, history_index_hit = false;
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
  bool color_changed = false;
  bool mode_blocked = false;
  const MemFile *dictionary = nullptr;
  bool libraries_verified = false;
  bool library_mismatch = false;
  /* Shared decisions are per walk, never a property of the cached partition. */
  Set<uint32_t> shared_restore;
  bool multi = false;
  Scene *batch_scene = nullptr;
  ViewLayer *batch_layer = nullptr;
  ViewLayer *context_layer = nullptr;
  bool restores(uint32_t uid, uint32_t tab) const
  {
    return BKE_undo_owner_map_lookup(live_map, uid) == tab || shared_restore.contains(uid);
  }
  bool ready = false;
  int reused = 0, retained_sync = 0;
  struct Replay {
    unsigned live = 0, requested = 0, after_push = 0;
    int objects = 0, pairs = 0, saved = 0;
  } replay;
  /* A private relocation may be proved in a temporary reader projection. */
  Set<uint32_t> equal_objects;
  /* Adjacent history runs which share every chunk. Only the live reader
   * may consume these, after proving the current owner independently. */
  Set<uint32_t> history_identical;
  /* Selection-only differences proved in both allocation spaces. */
  Set<uint32_t> paired_layers;
  int identical_replays = 0, kept_groups = 0;
  /* Supplemental tags for an indexed object swap confined to layer state. */
  Map<uint32_t, unsigned> layer_swaps;
  Set<short> profiled_refusals;

#include "undo_tabs_narrow.hh"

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
    /* A changed target partition already requires the indexed proof.
     * Only a document cursor independently requires equal source owners. */
    const bool source_matches = (!stack.mixar_reuse_tab || !validated_target ||
                                 validated_target == live) &&
                                undo_tabs_same_partition(source_map, live);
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

  /* Indexed walks are reader-only. A differing tab partition can keep a
   * survivor only after its live and saved links have been checked. */
  void index_tab()
  {
    declined = "tab membership";
    aligned = false;
    changed = {};
    if (walk.entries.empty() || from->pages || to->pages || !source_map || move_only) {
      return;
    }
    auto index = std::make_unique<Membership>();
    const size_t capacity = walk.entries.size() * 2;
    if (!index->a.build(from->chunks.first(), capacity) ||
        !index->b.build(to->chunks.first(), capacity))
    {
      return;
    }
    index->rebound = !index->a.compatible(index->b);
    membership = std::move(index);
    ready = true;
  }

  void compare_live(const MemFile &probe, const uint32_t tab)
  {
    if (!dictionary || !probe.chunks.first()) {
      return;
    }
    from = &probe;
    const auto owned = [&](uint32_t uid) {
      return uid && restores(uid, tab);
    };
    /* A shared or kept owner can still be the target of an outgoing link.
     * Prove the entire address space, including foreign runs and globals.
     * A UID disappearing, appearing or changing address requires remapping. */
    if (multi) {
      if (!aligned || from->pages || to->pages) {
        index_tab();
        return;
      }
      /* In writer order compare every run, including kept IDs. A shared
       * first buffer already proves the address. Never skip a foreign UID. */
      bool fixed = true;
      const bool ordered = undo_tabs::collect_delta(
          from->chunks.first(), to->chunks.first(),
          [&](uint32_t uid, const MemFileChunk *a, const MemFileChunk *b) {
            if (!a->buf || !b->buf || a->size < 16 || b->size < 16 ||
                memcmp(a->buf + 8, b->buf + 8, 8))
            {
              fixed = false;
            }
            if (owned(uid)) {
              changed.add(uid, {a, b});
            }
          },
          [](uint32_t) { return true; });
      const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
      if (ordered && fixed && !(verify && !std::strcmp(verify, "1"))) {
        ready = true;
        declined = nullptr;
        return;
      }
      if (!fixed) {
        index_tab();
        return;
      }
      auto fast = std::move(changed);
      changed = {};
      Membership index;
      if (!index.a.build(from->chunks.first()) || !index.b.build(to->chunks.first()) ||
          index.a.runs.size() != index.b.runs.size())
      {
        index_tab();
        return;
      }
      for (const auto item : index.a.runs.items()) {
        const auto *other = index.b.find(item.key);
        if (!other || index.a.address(item.value) != index.b.address(other)) {
          index_tab();
          return;
        }
        if (owned(item.key) && !index.a.equal_run(index.b, item.key)) {
          changed.add(item.key, {item.value, other});
        }
      }
      if (ordered && fixed) {
        bool ok = fast.size() == changed.size();
        for (const auto item : fast.items()) {
          const auto *pair = changed.lookup_ptr(item.key);
          ok &= pair && pair->source == item.value.source && pair->target == item.value.target;
        }
        std::fprintf(stderr, "UNDO_TAB_RUNS result=%s\n", ok ? "ok" : "mismatch");
      }
      ready = true;
      declined = nullptr;
      return;
    }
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
    const bool shared = multi && ready && shared_restore.contains(id.session_uid) &&
                        ((aligned && !membership) || (membership && references_proven));
    if ((!ready && !local_reader) || (membership && membership->rebound && !references_proven) ||
        (!metadata_only && id.recalc_after_undo_push) || ID_IS_LINKED(&id) ||
        id.id_type() == ID_LI || id.id_type() == ID_SCE ||
        (!metadata_only && changed.contains(id.session_uid)) ||
        (BKE_undo_owner_map_lookup(owners, id.session_uid) != tab && !shared))
    {
      return false;
    }
    if (membership &&
        ((!shared && (BKE_undo_owner_map_lookup(source_map, id.session_uid) != tab ||
                      BKE_undo_owner_map_lookup(live_map, id.session_uid) != tab)) ||
         !membership->a.matches(id) || !membership->b.matches(id) ||
         (!metadata_only && !membership->a.equal_run(membership->b, id.session_uid))))
    {
      return false;
    }
    return true;
  }
};

}  // namespace blender
