/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Ordinary saves have a global, order-sensitive hash collision sequence. During a
 * batch the parent's map is frozen. Encode hits directly. For each miss remember
 * the request in callback order (NOT byte order, e.g. write_pointer_array),
 * and the exact destination of its temporary index. Never scan raw payloads. */
struct DiskTokens {
  static constexpr uint64_t tag = uint64_t(1) << 63;
  const WriteData &source;
  std::vector<const void *> requests;
  Map<const void *, uint64_t> misses;
  std::vector<size_t> offsets;
  struct Start {
    size_t first;
    uint64_t hint;
  };
  std::vector<Start> starts;
  size_t position = 0;

  explicit DiskTokens(const WriteData &wd) : source(wd) {}

  uint64_t lookup(const void *address)
  {
    if (const auto *value = source.stable_address_ids.pointer_map.lookup_ptr(address)) {
      return *value;
    }
    /* Repeated fields resolve to the same token. Only the first request
     * consumes a hash hint, even when references cross ID boundaries. */
    return misses.lookup_or_add_cb(address, [&]() {
      requests.push_back(address);
      return tag | uint64_t(requests.size() - 1);
    });
  }

  void field(const void *value, size_t offset)
  {
    if (reinterpret_cast<uint64_t>(value) & tag) {
      offsets.push_back(position + offset);
    }
  }
};

/* ResourceScope reuses its addresses on every mesh, potentially on different
 * stacks. Intern the descriptor identity (ID, ordinal) instead. All high-bit
 * keys are private, never dereferenced and never used as file addresses.
 * The ordinary allocator still sees each first use in original callback
 * order. Distinct session UIDs leave 27 bits for a descriptor ordinal. */
struct MeshKeys {
  Map<const void *, uint64_t> descriptors;
  uint32_t uid = 0;
  /* Verification only. Serial replay uses a disjoint monotonic namespace,
   * independent of the parallel ID/ordinal construction. */
  uint64_t *serial_ordinal = nullptr;

  bool record(const void *data)
  {
    const uint64_t ordinal = descriptors.size() + 1;
    if (ordinal >= (uint64_t(1) << 27)) {
      return false;
    }
    /* Preserve the 59-bit identity but fold ordinal bits into the low
     * pointer hash. All 2^59 keys map injectively into the reserved half. */
    uint64_t key = (ordinal << 32) | uint64_t(uid);
    key ^= key >> 29;
    const uint64_t identity = serial_ordinal ? ((++*serial_ordinal << 4) | 1) : (key << 4);
    return descriptors.add(data, DiskTokens::tag | identity);
  }

  const void *key(const void *address) const
  {
    if (const uint64_t *value = descriptors.lookup_ptr(address)) {
      return reinterpret_cast<const void *>(*value);
    }
    return address;
  }

  void clear()
  {
    uid = 0;
    descriptors.clear_and_keep_capacity();
  }
};
