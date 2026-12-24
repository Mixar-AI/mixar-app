/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside the synthetic blender::deg namespace. The solver, worker
 * callbacks and stock walk come directly from the overlay. */
using Node = OperationNode;
enum ModifierMode { eModifierMode_Realtime = 1, eModifierMode_Render = 2 };
constexpr int BASE_ENABLED_RENDER = 4;
#define DEG_debug_print_eval(...)

namespace patch {
#include "dynamic.inc"
struct Snapshot {
  DynamicVisibility dynamic;
};
template<typename T> struct VectorSet : Vector<T> {
  void add(T key)
  {
    if (std::find(this->begin(), this->end(), key) == this->end())
      this->append(key);
  }
};
template<typename K, typename V> struct Map {
  struct Item {
    K key;
    V value;
  };
  Vector<Item> entries;
  void add_new(K key, V value) { entries.append({key, value}); }
  int64_t size() const { return entries.size(); }
  const auto &items() const { return entries; }
  V lookup_default(K key, V fallback) const
  {
    for (const auto &item : entries)
      if (item.key == key)
        return item.value;
    return fallback;
  }
};
}  // namespace patch
