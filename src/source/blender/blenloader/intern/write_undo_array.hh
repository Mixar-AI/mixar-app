/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLO_undo_array.hh"

namespace blender::undo_encode {

/* Accept exactly one relocated array in an otherwise byte-identical single
 * chunk. Compare the entire run including all block headers and padding. */
inline uint64_t detached_key(const MemFile &before,
                             const MemFile &after,
                             const MemFileChunk &a,
                             const MemFileChunk &b)
{
  if (a.size != b.size || a.size < 32 || !before.shared_storage || !after.shared_storage) {
    return 0;
  }
  uint64_t len;
  uint32_t small;
  memcpy(&len, b.buf + 16, 8);
  memcpy(&small, b.buf + 4, 4);
  if ((len == sizeof(Mesh)) == (small == sizeof(Mesh))) {
    return 0;
  }
  const size_t h = len == sizeof(Mesh) ? 32 : 24;
  uint64_t key = 0;
  for (size_t at = 0; at < b.size;) {
    const char *x = a.buf + at, *y = b.buf + at;
    if (b.size - at < h || memcmp(x, y, h)) {
      return 0;
    }
    uint64_t n = 0, nr = 0;
    int sdna;
    memcpy(&n, y + (h == 32 ? 16 : 4), h == 32 ? 8 : 4);
    memcpy(&nr, y + (h == 32 ? 24 : 20), h == 32 ? 8 : 4);
    memcpy(&sdna, y + (h == 32 ? 4 : 16), 4);
    at += h;
    if (n > b.size - at) {
      return 0;
    }
    if (memcmp(x + h, y + h, n)) {
      if (key || nr != 1 || n != sizeof(AttributeArray) ||
          sdna != dna::sdna_struct_id_get<AttributeArray>())
      {
        return 0;
      }
      memcpy(&key, x + h + offsetof(AttributeArray, data), 8);
      /* Retaining an extra large pin can cost more than the saved chunk. */
      if (!key ||
          before.shared_storage->size_by_address_id.lookup_default(key, SIZE_MAX) > b.size / 2 ||
          !undo_tabs::same_array(before, after, x + h, y + h))
      {
        return 0;
      }
    }
    at += n;
  }
  return key;
}

/* Ordered main-thread join, after all write_shared decisions. Preserve the
 * new pin too: another ID may read it. Acquire the previous pin independently
 * before borrowing the chunk so merging/pruning the predecessor is safe. */
static void share_detached_positions(MemFileWriteData &mem)
{
  MemFile *a = mem.reference_memfile;
  MemFile &b = *mem.written_memfile;
  if (!a || !a->shared_storage || !b.shared_storage || a->shared_storage == b.shared_storage) {
    return;
  }
  bool appended = false;
  for (MemFileChunk &c : b.chunks) {
    if (c.is_identical || !c.id_session_uid || c.size < sizeof(Mesh) + 24) {
      continue;
    }
    auto same = [&](const void *link) {
      return link && static_cast<const MemFileChunk *>(link)->id_session_uid == c.id_session_uid;
    };
    int code;
    memcpy(&code, c.buf, 4);
    if (code != ID_ME || same(c.next) || same(c.prev)) {
      continue;
    }
    auto *prev = mem.id_session_uid_mapping.lookup_default(c.id_session_uid, nullptr);
    if (!prev || same(prev->next)) {
      continue;
    }
    const uint64_t key = detached_key(*a, b, *prev, c);
    if (!key) {
      continue;
    }
    auto &pins = *b.shared_storage;
    const auto pin = a->shared_storage->sharing_info_by_address_id.lookup(key);
    const size_t bytes = a->shared_storage->size_by_address_id.lookup(key);
    if (!pins.sharing_info_by_address_id.add(key, pin)) {
      continue;
    }
    pins.size_by_address_id.add_new(key, bytes);
    pins.order.append({key, pin.data, pin.sharing_info, bytes});
    appended = true;
    pin.sharing_info->add_user();
    const size_t charge = bytes / pin.sharing_info->strong_users();
    pins.charge += charge;
    b.size += charge;
    b.size -= c.size;
    MEM_delete(c.buf);
    c.buf = prev->buf;
    c.is_identical = prev->is_identical_future = true;
  }
  /* Tail pins are discovered after the ordered writer finishes. An identical
   * next step can recover the pooled table once that suffix is complete. */
  auto *previous = a->shared_storage;
  auto *current = b.shared_storage;
  if (appended && current->pooled && previous->pooled &&
      current->order.size() == current->sharing_info_by_address_id.size() &&
      current->order == previous->order)
  {
    BLI_assert(BLI_thread_is_main());
    b.size = b.size - current->charge + previous->charge;
    ++previous->files;
    b.shared_storage = previous;
    MEM_delete(current);
  }
}

}  // namespace blender::undo_encode
