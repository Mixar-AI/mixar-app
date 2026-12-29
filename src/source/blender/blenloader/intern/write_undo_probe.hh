/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside undo_encode. A probe only lives through the synchronous
 * walk. A matching run borrows both bytes and existing array users from
 * the comparison step. No persistent memfile may contain these headers. */
static bool probe_pins(const auto &pins, const MemFile &previous);

struct Probe {
  Vector<MemFileChunk> &headers;
  Map<uint64_t, uint64_t> borrowed;
  MemFile *out;
  const Vector<ID *> *ids = nullptr;
  const Vector<ID *> *linked_ids = nullptr;
  int64_t used = 0;
  Map<uint32_t, bool> audit_owners;
  bool owners_indexed = false;
  uint32_t absent_uid = 0, resume_uid = 0;
  const MemFileChunk *resume = nullptr;
  size_t pinned_blocks = 0, fragments = 0, compared_bytes = 0;
  size_t skipped_owners = 0, pinned_bytes = 0;

  Probe(Vector<MemFileChunk> &headers, MemFile *out) : headers(headers), out(out) {}

  /* BLO_memfile_chunk_add advances the cursor and sets the matched
   * predecessor's future bit. Shadow that one header on serial barriers.
   * The oracle still checks actual future bits in verification mode. */
  static MemFileChunk *reference(WriteData &wd, MemFileChunk &scratch)
  {
    auto *ref = wd.mem.reference_current_chunk;
    if (ref && probing && !checking && !serial_replay) {
      scratch = *ref;
      return &scratch;
    }
    return ref;
  }

  bool claim_pins(WriteData &wd, const auto &pins, bool ordered)
  {
    if (pins.is_empty()) {
      return true;
    }
    if (ordered) {
      for (const Pin &pin : pins) {
        if (pin.address != uint64_t(pin.data)) {
          return false;
        }
      }
      if (OrderedPins::accept(*out, &pins[0], pins.size())) {
        return true;
      }
      /* A preceding fallback in this very range can end prefix matching.
       * Check every unconsumed pin against the reference before borrowing. */
      if (!probe_pins(pins, *wd.mem.reference_memfile)) {
        return false;
      }
    }
    const auto *store = out->shared_storage;
    int64_t added = 0;
    for (const Pin &pin : pins) {
      if ((store && store->sharing_info_by_address_id.contains(pin.address)) ||
          !borrowed.add(registry_key(wd, pin.address), pin.address))
      {
        while (added) {
          borrowed.remove(registry_key(wd, pins[--added].address));
        }
        return false;
      }
      ++added;
    }
    return true;
  }

  bool claim(WriteData &wd, Result &result, bool ordered = false)
  {
    const bool accepted = result.probe_slice ? claim_pins(wd, *result.probe_slice, ordered) :
                                               claim_pins(wd, result.pins, ordered);
    if (!accepted) {
      return false;
    }
    MemFileChunk &c = headers[used++];
    c = *result.reference;
    c.next = c.prev = nullptr;
    c.is_identical = c.is_identical_future = true;
    BLI_addtail(&out->chunks, &c);
    wd.mem.reference_current_chunk = static_cast<MemFileChunk *>(result.reference->next);
    if (checking) {
      result.reference->is_identical_future = true;
    }
    return true;
  }

  /* The serial oracle compares the entire registry. Materialize the borrowed
   * subset only for that comparison. Run after the final serial callback. */
  void expand(const MemFile &previous)
  {
    if (!used || borrowed.size() == 0) {
      return;
    }
    if (!out->shared_storage) {
      out->shared_storage = MEM_new<MemFileSharedStorage>(__func__);
    }
    auto &dest = *out->shared_storage;
    for (const auto item : borrowed.items()) {
      const auto &from = *previous.shared_storage;
      const auto *pin = from.sharing_info_by_address_id.lookup_ptr(item.value);
      dest.sharing_info_by_address_id.add_new(item.value, *pin);
      dest.size_by_address_id.add_new(item.value, *from.size_by_address_id.lookup_ptr(item.value));
      pin->sharing_info->add_user();
    }
  }

  static void unlink(MemFile *file, Vector<MemFileChunk> &headers)
  {
    /* Headers are dense in publication order. The prefix and suffix are
     * ordinary chunks. Unlink before the ordinary per-chunk destructor. */
    for (MemFileChunk &chunk : headers) {
      if (!chunk.buf) {
        break;
      }
      BLI_remlink(&file->chunks, &chunk);
    }
    headers.clear();
  }
};
static thread_local Probe *live_probe = nullptr;

static bool borrowed_pin(const WriteData &wd, uint64_t key)
{
  return live_probe && live_probe->out == wd.mem.written_memfile &&
         live_probe->borrowed.contains(registry_key(wd, key));
}

/* Compare in the worker before releasing its private buffer. A shared write
 * can be omitted only if the previous step pins the same immutable allocation
 * and size. Ordered first-use arbitration still happens on the main thread. */
static bool probe_pins(const auto &pins, const MemFile &previous)
{
  const auto *store = previous.shared_storage;
  for (const Pin &pin : pins) {
    if (!store || pin.address != uint64_t(pin.data)) {
      return false;
    }
    const auto *entry = store->sharing_info_by_address_id.lookup_ptr(pin.address);
    if (!entry || entry->data != pin.data || entry->sharing_info != pin.owner ||
        store->size_by_address_id.lookup_default(pin.address, SIZE_MAX) != pin.bytes)
    {
      return false;
    }
  }
  return true;
}
