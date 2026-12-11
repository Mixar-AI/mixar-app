/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Mixar: see `bpy_rna_node_liveness.hh` (mixar-backend#2232).
 *
 * The release hook runs for every `bNode` and `bNodeSocket` Blender frees, on any thread
 * (evaluated copies are freed by depsgraph workers). It returns after one atomic load while no
 * wrapper is tracked. Otherwise a mutex guards the registry; wrappers are tracked and untracked
 * with the GIL held, and the hook clears only the three raw pointer fields (`type` last) without
 * freeing `PointerRNA::ancestors` or dereferencing the freed address.
 *
 * Invariant: a slot is registered exactly while its `type` is a node or socket type (the wrapper
 * init functions untrack the old pointer before overwriting it, and the hook erases what it
 * clears). So creating or freeing any other wrapper, the common case, never takes the lock.
 */

#include <atomic>
#include <mutex>
#include <unordered_map>

#include "BKE_node_mixar.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_rna_node_liveness.hh"

namespace blender {

namespace {

struct Registry {
  std::mutex mutex;
  /** Node or socket address -> wrapper `PointerRNA` slots currently holding it. */
  std::unordered_multimap<const void *, PointerRNA *> by_address;
  /** Tracked slot -> address it was keyed under (so untrack never relies on `slot->data`). */
  std::unordered_map<PointerRNA *, const void *> by_slot;
};

std::atomic<size_t> tracked_num{0};

Registry &registry()
{
  /* Never destroyed: the hook may still run while the process exits. */
  static Registry *instance = new Registry();
  return *instance;
}

bool is_node_or_socket_type(const StructRNA *type)
{
  return type != nullptr &&
         (RNA_struct_is_a(type, RNA_Node) || RNA_struct_is_a(type, RNA_NodeSocket));
}

void erase_slot_locked(Registry &reg,
                       std::unordered_map<PointerRNA *, const void *>::iterator slot_it)
{
  const PointerRNA *slot = slot_it->first;
  const void *address = slot_it->second;
  reg.by_slot.erase(slot_it);

  auto [first, last] = reg.by_address.equal_range(address);
  for (auto it = first; it != last; ++it) {
    if (it->second == slot) {
      reg.by_address.erase(it);
      tracked_num.fetch_sub(1, std::memory_order_release);
      return;
    }
  }
}

void release_listener(const void *address)
{
  if (tracked_num.load(std::memory_order_acquire) == 0) {
    return;
  }
  Registry &reg = registry();
  std::scoped_lock lock(reg.mutex);
  auto [first, last] = reg.by_address.equal_range(address);
  if (first == last) {
    return;
  }
  size_t cleared = 0;
  for (auto it = first; it != last; ++it) {
    PointerRNA *slot = it->second;
    /* Clear only the raw pointer fields; never reassign the PointerRNA or free its ancestors
     * vector from a depsgraph worker thread. */
    slot->data = nullptr;
    slot->owner_id = nullptr;
    /* `type` last: an untrack that reads it as null skips the lock (see below). */
    std::atomic_thread_fence(std::memory_order_release);
    slot->type = nullptr;
    reg.by_slot.erase(slot);
    cleared++;
  }
  reg.by_address.erase(first, last);
  tracked_num.fetch_sub(cleared, std::memory_order_release);
}

}  // namespace

void BPy_rna_node_liveness_init()
{
  bke::node_mixar_release_listener_set(release_listener);
}

void BPy_rna_node_liveness_track(PointerRNA *slot)
{
  if (slot->data == nullptr || !is_node_or_socket_type(slot->type)) {
    return;
  }
  Registry &reg = registry();
  std::scoped_lock lock(reg.mutex);
  if (const auto slot_it = reg.by_slot.find(slot); slot_it != reg.by_slot.end()) {
    erase_slot_locked(reg, slot_it);
  }
  const void *address = slot->data;
  reg.by_address.emplace(address, slot);
  reg.by_slot.emplace(slot, address);
  tracked_num.fetch_add(1, std::memory_order_release);
}

void BPy_rna_node_liveness_untrack(PointerRNA *slot)
{
  /* Registered slots have a node or socket type; a slot the hook cleared (type null) may still
   * be mid-erase, so that case takes the lock too. Every other wrapper returns here. */
  if (slot->type != nullptr && !is_node_or_socket_type(slot->type)) {
    return;
  }
  if (tracked_num.load(std::memory_order_acquire) == 0) {
    return;
  }
  Registry &reg = registry();
  std::scoped_lock lock(reg.mutex);
  if (const auto slot_it = reg.by_slot.find(slot); slot_it != reg.by_slot.end()) {
    erase_slot_locked(reg, slot_it);
  }
}

}  // namespace blender
