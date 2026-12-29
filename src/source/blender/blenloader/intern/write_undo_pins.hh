/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

static bool enabled_legacy_pages()
{
  const char *policy = std::getenv("MIXAR_UNDO_PAGES");
  return policy && STREQ(policy, "0");
}

/* Inside undo_encode. Only a prefix of a proven unique insertion order can
 * replace set insertion. Never assume uniqueness from an ID or its tags. */
struct OrderedPins {
  MemFile &file;
  MemFileSharedStorage *source;
  bool pooled;
  int64_t matched = 0;
  OrderedPins *outer;
  static inline thread_local OrderedPins *current = nullptr;

  OrderedPins(MemFile &out, MemFile *previous, bool budgeted = false)
      : file(out), source(previous ? previous->shared_storage : nullptr), outer(current)
  {
    /* An explicit memory limit uses Blender's per-step fractional charges
     * for pruning, so retain its exact strong-user accounting in this case. */
    pooled = !budgeted && !enabled_legacy_pages();
    current = this;
    if (source && (source->pooled != pooled || source->order.is_empty() ||
                   size_t(source->order.size()) != size_t(source->sharing_info_by_address_id.size())))
    {
      source = nullptr;
    }
  }

  ~OrderedPins()
  {
    /* Until finish or materialize publishes the table, only this scope
     * owns the per-file users taken for the matched prefix. */
    if (source && !pooled) {
      for (int64_t i = 0; i < matched; ++i) {
        source->order[i].owner->remove_user_and_delete_if_last();
      }
    }
    current = outer;
  }

  static bool active(const MemFile &out)
  {
    return current && &current->file == &out;
  }

  static void remember(MemFile &out, const Pin &pin)
  {
    if (active(out)) {
      auto &table = *out.shared_storage;
      table.pooled = current->pooled;
      table.order.append(pin);
    }
  }

  /* The source still pins the prefix. Acquire independent users only when
   * the new file really needs a different table. */
  void materialize()
  {
    if (matched) {
      auto *store = MEM_new<MemFileSharedStorage>(__func__);
      store->pooled = pooled;
      store->sharing_info_by_address_id.reserve(source->order.size());
      store->size_by_address_id.reserve(source->order.size());
      store->order.reserve(source->order.size());
      for (int64_t i = 0; i < matched; ++i) {
        const Pin &pin = source->order[i];
        store->sharing_info_by_address_id.add_new(pin.address, {pin.owner, pin.data});
        store->size_by_address_id.add_new(pin.address, pin.bytes);
        store->order.append(pin);
        if (pooled) {
          pin.owner->add_user();
          const size_t bytes = pin.bytes / pin.owner->strong_users();
          file.size += bytes;
          store->charge += bytes;
        }
      }
      file.shared_storage = store;
    }
    source = nullptr;
  }

  static bool accept(MemFile &out, const Pin *pins, int64_t count)
  {
    if (!active(out) || !current->source) {
      return false;
    }
    auto &self = *current;
    const auto &order = self.source->order;
    if (count > order.size() - self.matched ||
        !std::equal(pins, pins + count, order.begin() + self.matched))
    {
      self.materialize();
      return false;
    }
    for (int64_t i = 0; !self.pooled && i < count; ++i) {
      pins[i].owner->add_user();
      out.size += pins[i].bytes / pins[i].owner->strong_users();
    }
    self.matched += count;
    return true;
  }

  void finish()
  {
    if (!source) {
      return;
    }
    if (matched != source->order.size()) {
      materialize();
      return;
    }
    if (pooled) {
      file.size += source->charge;
    }
    BLI_assert(BLI_thread_is_main());
    ++source->files;
    file.shared_storage = source;
    source = nullptr;
  }
};
