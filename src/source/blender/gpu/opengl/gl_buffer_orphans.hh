/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <atomic>
#include <cstddef>
#include <mutex>
#include <unordered_map>
#include <utility>
#include <vector>

namespace blender::gpu {

/* One GL backend/share group at a time. Context::context_id is monotonically
 * allocated, including zero. Never dereference an owner from a freeing thread.
 * Mesa records foreign deletes in a set scanned during buffer creation. */
template<typename Sync> class GLBufferOrphans {
  struct Batch {
    std::vector<unsigned int> ids;
    std::vector<Sync> fences;
  };

  std::mutex mutex_;
  std::unordered_map<int, Batch> owners_;
  Batch retired_;
  int first_context_ = 0;
  std::atomic<size_t> queued_{0};

  template<typename Delete> static void submit(const Batch &batch, Delete &del)
  {
    for (Sync fence : batch.fences) {
      del.fence(fence);
    }
    /* Also bounds conversion to GLsizei. Large foreign batches normally take one call. */
    constexpr size_t max_batch = 1 << 20;
    for (size_t i = 0; i < batch.ids.size(); i += max_batch) {
      const size_t remaining = batch.ids.size() - i;
      del.buffers(int(remaining < max_batch ? remaining : max_batch), batch.ids.data() + i);
    }
  }

 public:
  static constexpr int no_context = -1;

  /* Backend creation/destruction is serialized by backend_users_mutex.
   * A worker can still discard an old allocation after the last context
   * destroyed its GL namespace. Never delete that name in the new one. */
  void end_share_group(int first_new_context)
  {
    std::lock_guard lock(mutex_);
    first_context_ = first_new_context;
    owners_.clear();
    retired_ = {};
    queued_ = 0;
  }

  void add_context(int context)
  {
    std::lock_guard lock(mutex_);
    owners_.try_emplace(context);
  }

  bool pending() const
  {
    return queued_.load(std::memory_order_relaxed) != 0;
  }

  bool pending(int context)
  {
    if (!pending()) {
      return false;
    }
    std::lock_guard lock(mutex_);
    auto it = owners_.find(context);
    return !retired_.ids.empty() || (it != owners_.end() && !it->second.ids.empty());
  }

  template<typename Delete>
  void release(int active, int owner, unsigned int id, Sync fence, Delete del)
  {
    if (!id) {
      return;
    }
    Batch ready;
    {
      std::lock_guard lock(mutex_);
      if (owner < first_context_) {
        return;
      }
      auto it = owners_.find(owner);
      const bool retired = it == owners_.end();
      Batch &batch = retired ? retired_ : it->second;
      batch.ids.push_back(id);
      if (fence) {
        batch.fences.push_back(fence);
      }
      ++queued_;
      /* Bound same-context residency even inside a long draw. Workers never call GL.
       * A foreign owner drains on activation, frame maintenance or destruction. */
      if (active == no_context || (!retired && active != owner) || batch.ids.size() < 256) {
        return;
      }
      queued_ -= batch.ids.size();
      std::swap(ready, batch);
    }
    submit(ready, del);
  }

  template<typename Delete> void drain(int active, bool destroying, Delete del)
  {
    if (active == no_context || (!destroying && !pending())) {
      return;
    }
    Batch own, retired;
    {
      std::lock_guard lock(mutex_);
      auto it = owners_.find(active);
      if (it == owners_.end()) {
        return;
      }
      std::swap(own, it->second);
      if (destroying) {
        /* A racing release either joined this batch or sees a retired owner. */
        owners_.erase(it);
      }
      std::swap(retired, retired_);
      queued_ -= own.ids.size() + retired.ids.size();
    }
    submit(own, del);
    submit(retired, del);
  }
};

}  // namespace blender::gpu
