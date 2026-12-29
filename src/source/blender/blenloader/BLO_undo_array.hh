/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_tabs {

/* rna_Mesh_vertices_begin asks for writable positions, even when the caller
 * only reads. The memfile pins the old span, so this creates a new allocation.
 * AttributeArray::data is the real shared-storage key, NOT a generated pointer.
 * Compare only the two pinned spans. No pointer from the stream is followed.
 * attribute_storage.cc passes size * CPPType::size to write_shared. */
inline bool same_array(const MemFile &from, const MemFile &to, const char *a, const char *b)
{
  if (!from.shared_storage || !to.shared_storage ||
      memcmp(a + offsetof(AttributeArray, size),
             b + offsetof(AttributeArray, size),
             sizeof(AttributeArray) - offsetof(AttributeArray, size)))
  {
    return false;
  }
  auto span = [](const MemFile &file, const char *bytes, size_t &size) -> const void * {
    uint64_t key, sharing;
    memcpy(&key, bytes + offsetof(AttributeArray, data), 8);
    memcpy(&sharing, bytes + offsetof(AttributeArray, sharing_info), 8);
    const auto &storage = *file.shared_storage;
    const auto *pin = storage.sharing_info_by_address_id.lookup_ptr(key);
    size = storage.size_by_address_id.lookup_default(key, SIZE_MAX);
    return pin && sharing && uint64_t(pin->sharing_info) == sharing &&
                   uint64_t(pin->data) == key && size != SIZE_MAX ?
               pin->data :
               nullptr;
  };
  size_t na, nb;
  const void *x = span(from, a, na), *y = span(to, b, nb);
  return x && y && na == nb && !memcmp(x, y, na);
}

}  // namespace blender::undo_tabs
