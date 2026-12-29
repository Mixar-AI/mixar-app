/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace undo_encode {

/* Walk only headers in the saved run. A suffix of arbitrary payload
 * bytes that happens to resemble a BHead cannot establish a pin. */
static bool pinned_block(const MemFileChunk *first,
                         const MemFileChunk *payload,
                         const void *data,
                         size_t bytes,
                         const MemFileChunk *resume = nullptr)
{
  if (!first || first->size < sizeof(BHead)) {
    return false;
  }
  BHead owner;
  memcpy(&owner, first->buf, sizeof(owner));
  if (owner.code != ID_ME || owner.len != sizeof(Mesh) || owner.nr != 1) {
    return false;
  }
  size_t skip = 0;
  for (const auto *c = resume ? resume : first; c && c != payload && c->id_session_uid == first->id_session_uid;
       c = static_cast<const MemFileChunk *>(c->next))
  {
    while (skip < c->size) {
      if (c->size - skip < sizeof(BHead)) {
        return false;
      }
      BHead head;
      memcpy(&head, c->buf + skip, sizeof(head));
      skip += sizeof(head);
      if (skip == c->size && c->next == payload) {
        return head.code == BLO_CODE_DATA && head.SDNAnr == 0 && head.nr == 1 &&
               head.old == data && head.len == int64_t(bytes);
      }
      if (head.len < 0 || size_t(head.len) > SIZE_MAX - skip) {
        return false;
      }
      skip += size_t(head.len);
    }
    skip -= c->size;
  }
  return false;
}

/* Only a synchronous comparison borrows history chunks. Preserve chunk
 * boundaries and the oracle's directional bits, even for a short tail. */
static bool borrow_pinned(WriteData &wd, const void *data, size_t bytes)
{
  auto &mem = wd.mem;
  auto *ref = mem.reference_current_chunk;
  const MemFile *target = mem.reference_memfile;
  if (!live_probe || live_probe->out != mem.written_memfile || stock() ||
      !target || target->pages || !ref || ref->id_session_uid != mem.current_id_session_uid ||
      !mem.written_memfile->probe_arena || !wd.buffer.chunk_size ||
      !target->shared_storage)
  {
    return false;
  }
  const auto *first = mem.id_session_uid_mapping.lookup_default(mem.current_id_session_uid, nullptr);
  const auto uid = mem.current_id_session_uid;
  const auto *resume = live_probe->resume_uid == uid ? live_probe->resume : nullptr;
  const uint64_t key = uint64_t(data);
  const auto *store = target->shared_storage;
  if (!undo_pinned::matches(store, key, bytes)) {
    const size_t estimate = store->size_by_address_id.lookup_default(key, SIZE_MAX);
    if (!first || first->size < sizeof(BHead) ||
        !face_sentinel<Mesh>(first->buf + sizeof(BHead), first->size - sizeof(BHead),
                             key, bytes, estimate) ||
        !undo_pinned::matches(store, key, estimate))
    {
      return false;
    }
  }
  /* A successfully consumed raw block ends exactly at a header boundary. */
  if (!pinned_block(first, ref, data, bytes, resume) ||
      !undo_pinned::covers(ref, bytes, wd.buffer.chunk_size, nullptr))
  {
    live_probe->compared_bytes += bytes;
    return false;
  }
  auto &out = *mem.written_memfile;
  live_probe->pinned_bytes += bytes;
  while (bytes) {
    auto *chunk = BLI_memarena_alloc<MemFileChunk>(out.probe_arena);
    *chunk = *ref;
    chunk->next = chunk->prev = nullptr;
    chunk->is_identical = chunk->is_identical_future = true;
    if (checking) {
      ref->is_identical_future = true;
    }
    BLI_addtail(&out.chunks, chunk);
    out.size += sizeof(*chunk);
    bytes -= ref->size;
    ref = static_cast<MemFileChunk *>(ref->next);
  }
  ++live_probe->pinned_blocks;
  live_probe->resume_uid = uid;
  live_probe->resume = ref;
  mem.reference_current_chunk = ref;
  return true;
}
}  // namespace undo_encode
