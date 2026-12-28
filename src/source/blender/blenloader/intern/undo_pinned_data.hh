/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <algorithm>
#include <cstdint>
#include <cstring>

namespace blender::undo_pinned {

/* A later owner can have an inline copy of an array that the first owner
 * already pinned. Only raw DATA with this exact extent qualifies. The pin
 * prevents both in-place writes and reuse of the address. */
template<class Storage> bool matches(const Storage *store, uint64_t key, size_t bytes)
{
  if (!store || !key || store->size_by_address_id.lookup_default(key, 0) != bytes) {
    return false;
  }
  const auto *pin = store->sharing_info_by_address_id.lookup_ptr(key);
  return pin && pin->sharing_info && uint64_t(pin->data) == key;
}

/* The entire payload must be isolated in whole chunks of this owner.
 * Check the whole range before advancing either cursor. */
template<class Chunk>
bool covers(const Chunk *chunk, size_t bytes, size_t stride, const char *verify)
{
  if (!chunk || !chunk->id_session_uid || !bytes) {
    return false;
  }
  const auto uid = chunk->id_session_uid;
  while (bytes) {
    if (!chunk || chunk->id_session_uid != uid || !chunk->size || chunk->size > bytes ||
        (stride && chunk->size != std::min(stride, bytes)) ||
        (verify && memcmp(chunk->buf, verify, chunk->size)))
    {
      return false;
    }
    if (verify) {
      verify += chunk->size;
    }
    bytes -= chunk->size;
    chunk = static_cast<const Chunk *>(chunk->next);
  }
  return true;
}
}  // namespace blender::undo_pinned
