/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender::undo_encode {

/* After strict raw byte comparison, check the optional storage substitution
 * against the untouched stock file. Do not call detached_key or same_array
 * here. The only permissible difference is one AttributeArray pointer pair.
 * Parse the oracle, never take a block length from the candidate. */
static bool oracle_array(const MemFile &file,
                         const MemFileChunk &chunk,
                         const MemFile &serial,
                         const MemFileChunk &raw,
                         uint64_t &key)
{
  if (!file.shared_storage || !serial.shared_storage || chunk.size != raw.size ||
      !chunk.is_identical || raw.is_identical || raw.size < 32)
  {
    return false;
  }
  int code;
  uint32_t small;
  memcpy(&code, raw.buf, 4);
  memcpy(&small, raw.buf + 4, 4);
  if (code != ID_ME) {
    return false;
  }
  const bool legacy = small == sizeof(Mesh);
  const size_t h = legacy ? 24 : 32;
  for (size_t pos = 0; pos + h <= raw.size;) {
    const char *header = raw.buf + pos;
    uint64_t len = 0, count = 0;
    int type;
    memcpy(&len, header + (legacy ? 4 : 16), legacy ? 4 : 8);
    memcpy(&count, header + (legacy ? 20 : 24), legacy ? 4 : 8);
    memcpy(&type, header + (legacy ? 16 : 4), 4);
    pos += h;
    if (len > raw.size - pos) {
      return false;
    }
    if (type == dna::sdna_struct_id_get<AttributeArray>() && count == 1 &&
        len == sizeof(AttributeArray) && !memcmp(chunk.buf, raw.buf, pos) &&
        !memcmp(chunk.buf + pos + 16, raw.buf + pos + 16, raw.size - pos - 16))
    {
      AttributeArray a{}, b{};
      memcpy(&a, chunk.buf + pos, sizeof(a));
      memcpy(&b, raw.buf + pos, sizeof(b));
      key = uint64_t(a.data);
      const auto &x = *file.shared_storage, &y = *serial.shared_storage;
      const auto *old = x.sharing_info_by_address_id.lookup_ptr(key);
      const auto *fresh = y.sharing_info_by_address_id.lookup_ptr(uint64_t(b.data));
      const size_t n = x.size_by_address_id.lookup_default(key, SIZE_MAX);
      return key && b.data && a.data != b.data && old && fresh && n != SIZE_MAX &&
             !y.sharing_info_by_address_id.contains(key) &&
             n == y.size_by_address_id.lookup_default(uint64_t(b.data), SIZE_MAX) &&
             old->data == a.data && fresh->data == b.data &&
             uint64_t(old->sharing_info) == uint64_t(a.sharing_info) &&
             uint64_t(fresh->sharing_info) == uint64_t(b.sharing_info) &&
             !memcmp(old->data, fresh->data, n);
    }
    pos += len;
  }
  return false;
}

static bool verify_detached(MemFile *previous, MemFile &file, const MemFile &serial, uint32_t &uid)
{
  if (!previous || !previous->shared_storage || !file.shared_storage || !serial.shared_storage) {
    return true;
  }
  MemFileWriteData mem{};
  mem.reference_memfile = previous;
  mem.written_memfile = &file;
  for (MemFileChunk &c : previous->chunks) {
    mem.id_session_uid_mapping.add(c.id_session_uid, &c);
  }
  share_detached_positions(mem);
  const auto *raw = serial.chunks.first();
  int64_t added = 0;
  for (const auto &chunk : file.chunks) {
    uid = chunk.id_session_uid;
    if (!raw || uid != raw->id_session_uid || chunk.size != raw->size) {
      return false;
    }
    if (chunk.is_identical != raw->is_identical || memcmp(chunk.buf, raw->buf, raw->size)) {
      uint64_t key = 0;
      const auto *ref = mem.id_session_uid_mapping.lookup_default(uid, nullptr);
      if (!ref || ref->buf != chunk.buf || !ref->is_identical_future ||
          !oracle_array(file, chunk, serial, *raw, key))
      {
        return false;
      }
      ++added;
    }
    raw = static_cast<const MemFileChunk *>(raw->next);
  }
  uid = 0;
  return !raw && file.shared_storage->sharing_info_by_address_id.size() ==
                     serial.shared_storage->sharing_info_by_address_id.size() + added;
}
}  // namespace blender::undo_encode
