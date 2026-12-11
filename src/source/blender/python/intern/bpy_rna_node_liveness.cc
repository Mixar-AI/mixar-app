/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Mixar: see `bpy_rna_node_liveness.hh` (mixar-backend#2232, mixar-backend#2205).
 *
 * The release hook runs for every `bNode`, `bNodeSocket` and ID Blender frees, on any thread
 * (evaluated copies are freed by depsgraph workers), so it never takes the GIL: a script that
 * evaluates the depsgraph holds it while those workers run. It returns after one atomic load
 * while no wrapper is tracked, and after a second one when no tracked address shares the freed
 * address's filter bucket: some wrapper is alive at nearly any time in the app, and almost
 * nothing that is freed has one. Otherwise a mutex guards the registry; wrappers are tracked and
 * untracked with the GIL held, and the hook clears only the three raw pointer fields (`owner_id`
 * last) without freeing `PointerRNA::ancestors` or dereferencing the freed address.
 *
 * Invariant: a tracked slot has an owner ID or a node/socket type until the hook clears it (the
 * wrapper init functions untrack the old pointer before overwriting it, and the hook erases what
 * it clears). So creating or freeing a wrapper of data no ID owns (`bpy.context`, `bpy.data`,
 * UI layouts) never takes the lock.
 *
 * Every wrapper of ID-owned data goes through here, so track and untrack are O(1): the slots
 * keyed under one address form a circular doubly linked list around a head node, and the nodes
 * are the values of two node-based hash maps, whose addresses are stable. Untrack unlinks with
 * one lookup and never walks a list: one ID can have 100k live wrappers (`list(mesh.vertices)`).
 * Not an open-addressing table: a wrapper created and freed at the same address in a loop
 * (`ob.location` each iteration) leaves a removed slot behind every time. Most wrappers live
 * for one expression, so a few emptied map nodes are kept and reused instead of freed.
 */

#include <atomic>
#include <cstdint>
#include <mutex>
#include <tuple>
#include <unordered_map>
#include <vector>

#include "BKE_node_mixar.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_rna_node_liveness.hh"

namespace blender {

namespace {

/** A list node: a tracked slot, or the head of one address's list (`slot` is null). */
struct SlotNode {
  SlotNode *prev = nullptr;
  SlotNode *next = nullptr;
  PointerRNA *slot = nullptr;
  /** The address the slot is keyed under (so untrack never relies on the slot's own fields). */
  const void *address = nullptr;
};

using SlotMap = std::unordered_map<PointerRNA *, SlotNode>;

/** How many emptied `by_slot` nodes are kept for the next tracked wrapper. */
constexpr size_t spare_nodes_max = 64;

struct Registry {
  std::mutex mutex;
  /** Node, socket or owner ID address -> head of the list of slots keyed under it. */
  std::unordered_map<const void *, SlotNode> by_address;
  /** Tracked wrapper `PointerRNA` slot -> its node in that list. */
  SlotMap by_slot;
  /** Map nodes of untracked slots, reused by the next track. */
  std::vector<SlotMap::node_type> spare_nodes;
  /** Set when Python RNA shuts down: nothing is tracked or cleared after that. */
  bool is_shut_down = false;

  Registry()
  {
    /* A power of two: libc++ then masks the hash instead of dividing by a prime. */
    by_slot.rehash(1024);
    by_address.rehash(1024);
    spare_nodes.reserve(spare_nodes_max);
  }
};

std::atomic<size_t> tracked_num{0};

/** The release hook's lock-free pre-check: how many tracked addresses fall in each bucket. */
constexpr int address_filter_bits = 16;
std::atomic<uint32_t> address_filter[size_t(1) << address_filter_bits];

std::atomic<uint32_t> &address_filter_bucket(const void *address)
{
  /* Fibonacci hashing of the address, without its alignment bits. */
  const uint64_t hash = (uint64_t(uintptr_t(address)) >> 4) * 0x9E3779B97F4A7C15ull;
  return address_filter[hash >> (64 - address_filter_bits)];
}

/** Every address with a list head counts once in its bucket: add and remove heads here. */
SlotNode &head_ensure_locked(Registry &reg, const void *address)
{
  const auto [head_it, is_new] = reg.by_address.try_emplace(address);
  SlotNode &head = head_it->second;
  if (is_new) {
    head.prev = head.next = &head;
    head.address = address;
    address_filter_bucket(address).fetch_add(1, std::memory_order_release);
  }
  return head;
}

void head_erase_locked(Registry &reg, const void *address)
{
  if (reg.by_address.erase(address)) {
    address_filter_bucket(address).fetch_sub(1, std::memory_order_release);
  }
}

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

/**
 * The address whose release invalidates `slot`: nodes and sockets are freed one by one inside
 * their tree, everything else an ID owns goes when the ID is freed. Null: not tracked.
 */
const void *key_address(const PointerRNA &slot)
{
  if (slot.data == nullptr) {
    return nullptr;
  }
  if (slot.data == slot.owner_id) {
    /* The ID itself and its own properties, the common case: no type walk. */
    return slot.owner_id;
  }
  return is_node_or_socket_type(slot.type) ? slot.data : slot.owner_id;
}

/** Take `node` out of its list; the list's head goes with its last slot. */
void unlink_locked(Registry &reg, const SlotNode &node)
{
  node.prev->next = node.next;
  node.next->prev = node.prev;
  if (node.prev == node.next) {
    /* Only the head is left. */
    head_erase_locked(reg, node.address);
  }
}

void untrack_locked(Registry &reg, PointerRNA *slot)
{
  const auto it = reg.by_slot.find(slot);
  if (it == reg.by_slot.end()) {
    return;
  }
  unlink_locked(reg, it->second);
  if (reg.spare_nodes.size() < spare_nodes_max) {
    reg.spare_nodes.push_back(reg.by_slot.extract(it));
  }
  else {
    reg.by_slot.erase(it);
  }
  tracked_num.fetch_sub(1, std::memory_order_release);
}

void release_listener(const void *address)
{
  if (tracked_num.load(std::memory_order_acquire) == 0 ||
      address_filter_bucket(address).load(std::memory_order_acquire) == 0)
  {
    return;
  }
  Registry &reg = registry();
  std::scoped_lock lock(reg.mutex);
  const auto head_it = reg.by_address.find(address);
  if (head_it == reg.by_address.end()) {
    return;
  }
  const SlotNode *head = &head_it->second;
  size_t cleared = 0;
  for (const SlotNode *node = head->next; node != head; cleared++) {
    PointerRNA *slot = node->slot;
    node = node->next;
    /* Clear only the raw pointer fields; never reassign the PointerRNA or free its ancestors
     * vector from a depsgraph worker thread. */
    slot->data = nullptr;
    slot->type = nullptr;
    /* `owner_id` last: an untrack that reads it as null with a type still set skips the lock
     * (see below), which no tracked slot may ever show. */
    std::atomic_thread_fence(std::memory_order_release);
    slot->owner_id = nullptr;
    reg.by_slot.erase(slot);
  }
  head_erase_locked(reg, address);
  tracked_num.fetch_sub(cleared, std::memory_order_release);
}

}  // namespace

void BPy_rna_node_liveness_init()
{
  {
    /* Python can be restarted in one process (`BPY_python_reset`, on an app-template change). */
    Registry &reg = registry();
    std::scoped_lock lock(reg.mutex);
    reg.is_shut_down = false;
  }
  bke::node_mixar_release_listener_set(release_listener);
}

void BPy_rna_node_liveness_track(PointerRNA *slot)
{
  const void *address = key_address(*slot);
  if (address == nullptr) {
    return;
  }
  Registry &reg = registry();
  std::scoped_lock lock(reg.mutex);
  if (reg.is_shut_down) {
    return;
  }
  SlotMap::iterator slot_it;
  bool is_new;
  if (reg.spare_nodes.empty()) {
    std::tie(slot_it, is_new) = reg.by_slot.try_emplace(slot);
  }
  else {
    SlotMap::node_type spare = std::move(reg.spare_nodes.back());
    reg.spare_nodes.pop_back();
    spare.key() = slot;
    SlotMap::insert_return_type inserted = reg.by_slot.insert(std::move(spare));
    slot_it = inserted.position;
    is_new = inserted.inserted;
    if (!is_new) {
      reg.spare_nodes.push_back(std::move(inserted.node));
    }
  }
  SlotNode &node = slot_it->second;
  if (is_new) {
    tracked_num.fetch_add(1, std::memory_order_release);
  }
  else {
    unlink_locked(reg, node);
  }
  SlotNode &head = head_ensure_locked(reg, address);
  node.slot = slot;
  node.address = address;
  node.prev = &head;
  node.next = head.next;
  head.next->prev = &node;
  head.next = &node;
}

void BPy_rna_node_liveness_untrack(PointerRNA *slot)
{
  /* A tracked slot has an owner ID, or a node/socket type; one the hook cleared (no owner, no
   * type) may still be mid-erase, so that case takes the lock too. Every other wrapper, with a
   * type and no owner ID, returns here. */
  if (slot->owner_id == nullptr && slot->type != nullptr && !is_node_or_socket_type(slot->type)) {
    return;
  }
  if (tracked_num.load(std::memory_order_acquire) == 0) {
    return;
  }
  Registry &reg = registry();
  std::scoped_lock lock(reg.mutex);
  untrack_locked(reg, slot);
}

void BPy_rna_node_liveness_release(const void *address)
{
  release_listener(address);
}

void BPy_rna_node_liveness_exit()
{
  Registry &reg = registry();
  std::scoped_lock lock(reg.mutex);
  reg.is_shut_down = true;
  reg.spare_nodes.clear();
  reg.by_slot.clear();
  reg.by_address.clear();
  for (std::atomic<uint32_t> &bucket : address_filter) {
    bucket.store(0, std::memory_order_release);
  }
  tracked_num.store(0, std::memory_order_release);
}

}  // namespace blender
