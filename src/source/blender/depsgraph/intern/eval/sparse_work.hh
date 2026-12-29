/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <memory>
#include <vector>
#include <unordered_map>
#include <unordered_set>

namespace blender::deg::sparse {

inline bool enabled(const char *name)
{
  const char *value = std::getenv(name);
  return value && value[0] == '1' && !value[1];
}

/* One owner per graph. Only the evaluation coordinator mutates the vectors. The operation
 * flag remains authoritative. Membership is independent of flush visits and task claims. */
template<class Op, class Id> struct Work {
  std::unordered_map<Op *, int> stock;
  std::unordered_set<Op *> inert;
  std::vector<Op *> dirty;
  std::vector<Op *> copies;
  std::vector<Op *> parked;
  std::vector<Op *> revisited;
  std::vector<Id *> recalc;
  bool reseed = true;
  bool clear_all = true;
  bool rebuild_recalc = false;
  bool indexed = false;
  bool full = false;
  bool dense = false;

  bool stock_schedule() const { return full || dense; }

  /* Count distinct flushed owners. A hierarchy walk can reach almost every
   * object while omitting all its shading work. Keep that sparse. */
  void choose_scheduler(bool reader, size_t modified, size_t owners, size_t deferred)
  {
    const size_t active = modified - std::min(modified, deferred);
    dense = reader && !full && owners >= 512 && active * 4 >= owners * 3;
    if (dense) {
      reseed = clear_all = true;
      if (enabled("MIXAR_DEG_EVAL_TRACE"))
        std::fprintf(stderr, "MIXAR_DEG_EVAL scheduler=stock modified=%zu owners=%zu\n",
                     modified, owners);
    }
  }
  bool force_flush = false;
  bool verify = false;
  bool visibility_stable = false;
  bool direct_dag = true;
  bool built = false;
  int64_t check_appended = -1;
  std::atomic<bool> visibility_changed{false};
  std::atomic<bool> external_recalc{false};
  /* The writeback phase may outlive this graph generation. */
  std::shared_ptr<std::atomic_flag> evaluating = std::make_shared<std::atomic_flag>();

  /* Also called for an in-place patch, possibly with only the appended subgraph exposed.
   * Discard borrowed pointers without reading them. A build can restore NEEDS_UPDATE on
   * non-entry nodes. A patch can remove deferred nodes, even if the counts did not change. */
  void topology_changed()
  {
    /* A patch rebuilds live ID order before the next flush. Recover its sparse
     * clear list there if the previous one covered every pending direct tag. */
    rebuild_recalc = built && !clear_all;
    reseed |= !dirty.empty() || !parked.empty();
    stock.clear();
    inert.clear();
    dirty.clear();
    copies.clear();
    parked.clear();
    revisited.clear();
    recalc.clear();
    clear_all = true;
    indexed = false;
    visibility_stable = false;
  }

  void add(Op *op)
  {
    if (op->mixar_parked) {
      /* Still invisible and outside the dynamic stage. Only the flush visit mark
       * needs resetting unless the visibility walk actually wakes this operation. */
      revisited.push_back(op);
      return;
    }
    if (!op->mixar_listed) {
      op->mixar_listed = true;
      dirty.push_back(op);
      if (op->owner->type == decltype(op->owner->type)::COPY_ON_EVAL) {
        copies.push_back(op);
      }
    }
  }

  void touch(Id *id)
  {
    if (!clear_all && !id->mixar_recalc) {
      indexed = false;
      id->mixar_recalc = true;
      recalc.push_back(id);
    }
  }

  template<class Range, class Pending> void seed(const Range &all, Pending pending)
  {
    dirty.clear();
    copies.clear();
    parked.clear();
    revisited.clear();
    for (Op *op : all) {
      op->scheduled = false;
      op->mixar_parked = false;
      op->mixar_listed = false;
      if (pending(op)) {
        add(op);
      }
    }
    reseed = false;
  }

  void wake()
  {
    for (Op *op : parked) {
      op->mixar_parked = false;
    }
    dirty.insert(dirty.end(), parked.begin(), parked.end());
    parked.clear();
  }

  /* After all worker tasks join. Keep interrupted work active and retain invisible work
   * without repeatedly scanning it. Visibility propagation must wake it before scheduling. */
  template<class Pending, class Park> void finish(Pending pending, Park park)
  {
    for (Op *op : revisited) {
      op->scheduled = false;
    }
    revisited.clear();
    copies.clear();
    std::size_t count = 0;
    for (Op *op : dirty) {
      op->scheduled = false;
      if (!pending(op)) {
        op->mixar_listed = false;
      }
      else if (park(op)) {
        op->mixar_parked = true;
        parked.push_back(op);
      }
      else {
        dirty[count++] = op;
        if (op->owner->type == decltype(op->owner->type)::COPY_ON_EVAL) {
          copies.push_back(op);
        }
      }
    }
    dirty.resize(count);
  }
};

}  // namespace blender::deg::sparse
