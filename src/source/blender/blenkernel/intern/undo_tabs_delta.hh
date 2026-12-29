/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdint>
#include <vector>

namespace blender::undo_tabs {

/* mywrite_id_end flushes each ID. Compare entire runs in BOTH directions, including
 * a trailing added/removed DATA chunk. An identical buffer is shared by the memfile
 * chain, and cannot be reallocated while either step lives. Never dereference its
 * payload here. Only consult ownership on misalignment. Unowned UI
 * runs can come and go. Reordered owned runs require the UID index.
 * This is intentionally stricter than the semantic comparator used for attribution. */
template<typename Chunk, typename Changed, typename Owned>
bool collect_delta(const Chunk *a, const Chunk *b, Changed changed, Owned owned)
{
  auto advance = [](const Chunk *&cursor) { cursor = static_cast<const Chunk *>(cursor->next); };
  auto skip = [&](const Chunk *&cursor) {
    const uint32_t uid = cursor->id_session_uid;
    do {
      advance(cursor);
    } while (cursor && cursor->id_session_uid == uid);
  };
  while (a || b) {
    if (!a || !b || a->id_session_uid != b->id_session_uid) {
      if (a && !owned(a->id_session_uid)) {
        skip(a);
        continue;
      }
      if (b && !owned(b->id_session_uid)) {
        skip(b);
        continue;
      }
      return false;
    }
    const uint32_t uid = a->id_session_uid;
    const Chunk *start_a = a, *start_b = b;
    bool equal = true;
    do {
      equal &= a->buf == b->buf && a->size == b->size;
      advance(a);
      advance(b);
    } while (a && b && a->id_session_uid == uid && b->id_session_uid == uid);
    while (a && a->id_session_uid == uid) {
      equal = false;
      advance(a);
    }
    while (b && b->id_session_uid == uid) {
      equal = false;
      advance(b);
    }
    if (uid && !equal) {
      changed(uid, start_a, start_b);
    }
  }
  return true;
}

/* Membership changes. Keep the aligned path allocation-free. Only index on a
 * topology miss. The first BHead of every local ID run carries its original
 * address at offset eight in both 64-bit layouts. Compare it as an integer.
 * An address rebound to a different UID could hide a changed pointer even
 * inside a byte-identical ID. Require explicit link checks on a collision. */
template<typename Chunk> struct RunIndex {
  Map<uint32_t, const Chunk *> runs;
  /* A dense prefix covers fresh documents. Never allocate by the highest
   * session UID (a long-running editor can have arbitrarily large gaps). */
  std::vector<const Chunk *> dense;

  const Chunk *find(uint32_t uid) const
  {
    return uid < dense.size() ? dense[uid] : runs.lookup_default(uid, nullptr);
  }

  static uint64_t address(const Chunk *c)
  {
    uint64_t key;
    memcpy(&key, c->buf + 8, 8);
    return key;
  }

  static const Chunk *next(const Chunk *c)
  {
    return static_cast<const Chunk *>(c->next);
  }

  bool build(const Chunk *c, size_t capacity = 0)
  {
    dense.resize(capacity, nullptr);
    while (c) {
      const uint32_t uid = c->id_session_uid;
      if (uid) {
        if (!c->buf || c->size < 16 || !address(c)) {
          return false;
        }
        if (uid < dense.size()) {
          if (dense[uid]) {
            return false;
          }
          dense[uid] = c;
        }
        else if (!runs.add(uid, c)) {
          return false;
        }
      }
      do {
        c = next(c);
      } while (c && c->id_session_uid == uid);
    }
    return true;
  }

  bool matches(const ID &id) const
  {
    const Chunk *c = find(id.session_uid);
    return c && address(c) == uint64_t(&id);
  }

  bool equal_run(const RunIndex &other, uint32_t uid) const
  {
    const Chunk *a = find(uid);
    const Chunk *b = other.find(uid);
    if (!a || !b) {
      return false;
    }
    do {
      if (a->buf != b->buf || a->size != b->size) {
        return false;
      }
      a = next(a);
      b = next(b);
    } while (a && b && a->id_session_uid == uid && b->id_session_uid == uid);
    return (!a || a->id_session_uid != uid) && (!b || b->id_session_uid != uid);
  }

  /* Saved endpoints used for post-read witnesses also require a stable
   * key for every common UID. Fold that check into the collision scan. */
  bool compatible(const RunIndex &other, const bool fixed_keys = false) const
  {
    /* Both indexes include library runs and placeholders at the original
     * ID addresses. Within one Main, distinct ID allocations cannot alias.
     * An address rebound across the two populations must therefore occur
     * among the removed/relocated and the inserted/relocated IDs. Only
     * those addresses need a hash entry. */
    Map<uint64_t, uint32_t> lost;
    auto visit = [&](const RunIndex &one, const RunIndex &two, bool insert) {
      auto check = [&](const Chunk *c) {
        if (!c) {
          return true;
        }
        const uint32_t uid = c->id_session_uid;
        const Chunk *peer = two.find(uid);
        if (peer) {
          if (peer->buf == c->buf || address(peer) == address(c)) {
            return true;
          }
          if (fixed_keys) {
            return false;
          }
        }
        return insert ? lost.add(address(c), uid) : !lost.contains(address(c));
      };
      for (const auto *run : one.dense) {
        if (!check(run)) {
          return false;
        }
      }
      for (const auto item : one.runs.items()) {
        if (!check(item.value)) {
          return false;
        }
      }
      return true;
    };
    return visit(*this, other, true) && visit(other, *this, false);
  }
};

/* The last committed destination becomes the next source in either direction.
 * Borrow only immutable, materialized history runs. Step retirement or a push
 * drops the whole index before any chain can be spliced or re-encoded. */
template<class Chunk> struct HistoryRuns {
  RunIndex<Chunk> index;
  const Chunk *head = nullptr;
  uint64_t serial = 0;

  void remember(uint64_t step, const Chunk *first, RunIndex<Chunk> &&runs)
  {
    *this = {};
    if (step && first && runs.dense.size() + size_t(runs.runs.size()) <= 65536) {
      index = std::move(runs);
      head = first;
      serial = step;
    }
  }
  bool take(uint64_t step, const Chunk *first, RunIndex<Chunk> &out)
  {
    const bool hit = step && step == serial && head == first;
    if (hit)
      out = std::move(index);
    *this = {};
    return hit;
  }
};

}  // namespace blender::undo_tabs
