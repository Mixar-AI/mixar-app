/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_encode {

/* Diagnostic only. Walk logical blocks across physical chunk boundaries.
 * Report the first byte and first non-recalc member per paired ID, including
 * untouched IDs whose changed storage would otherwise be hidden by sharing. */
struct DiffStream {
  const MemFileChunk *chunk;
  size_t offset = 0;
  int index = 0;

  bool read(char *dst, size_t size)
  {
    while (size) {
      if (offset == chunk->size) {
        const auto *next = static_cast<const MemFileChunk *>(chunk->next);
        if (!next || next->id_session_uid != chunk->id_session_uid) {
          return false;
        }
        chunk = next;
        offset = 0;
        ++index;
      }
      const size_t n = std::min(size, chunk->size - offset);
      memcpy(dst, chunk->buf + offset, n);
      dst += n;
      offset += n;
      size -= n;
    }
    return true;
  }
};

static std::string diff_member(const SDNA &dna, int type, size_t &offset, size_t &len)
{
  if (type <= 0 || type >= dna.structs.size()) {
    offset = 0;
    return "DATA";
  }
  const auto *st = dna.structs[type];
  const std::string name(dna.types[st->type_index]);
  if (dna.types_size[st->type_index]) {
    offset %= dna.types_size[st->type_index];
  }
  for (int i = 0; i < st->members_num; ++i) {
    const auto &m = st->members[i];
    std::string field(dna.members[m.member_index]);
    const bool ptr = field.starts_with("*") || field.starts_with("(*");
    const size_t stride = ptr ? dna.pointer_size : dna.types_size[m.type_index];
    const size_t n = stride * dna.members_array_num[m.member_index];
    if (offset < n) {
      if (!ptr && m.type_index >= SDNA_TYPE_RAW_DATA) {
        const int nested = DNA_struct_find_index_without_alias(
            &dna, std::string(dna.types[m.type_index]).c_str());
        if (nested > 0 && nested != type) {
          return name + "." + diff_member(dna, nested, offset, len);
        }
      }
      len = stride;
      offset %= stride;
      return name + "." + field;
    }
    offset -= n;
  }
  offset = 0;
  return name + ".padding";
}

static void diff_id(const SDNA &dna, const MemFileChunk *old, const MemFileChunk *now, int h)
{
  DiffStream a{old}, b{now};
  if (now->size < h + sizeof(ID)) {
    return;
  }
  const char *name = now->buf + h + offsetof(ID, name);
  bool recalc = false;
  for (bool first = true;; first = false) {
    char x[32], y[32];
    bool left = a.read(x, h), right = b.read(y, h);
    if (!left || !right || memcmp(x, y, h)) {
      if (left || right) {
        std::fprintf(stderr,
                     "UNDO_DIFF uid=%u %.*s chunk=%d BHead ",
                     now->id_session_uid,
                     int(sizeof(ID::name)),
                     name,
                     b.index);
        for (auto *p : {left ? x : nullptr, right ? y : nullptr}) {
          if (p) {
            for (int i = 0; i < h; ++i) {
              std::fprintf(stderr, "%02x", unsigned(uint8_t(p[i])));
            }
          }
          else {
            std::fprintf(stderr, "missing");
          }
          std::fprintf(stderr, " ");
        }
        std::fprintf(stderr, "\n");
      }
      return;
    }
    size_t size = 0;
    int sdna;
    memcpy(&size, x + (h == 32 ? 16 : 4), h == 32 ? 8 : 4);
    memcpy(&sdna, x + (h == 32 ? 4 : 16), 4);
    const DiffStream start_a = a, start_b = b;
    for (size_t at = 0; at < size;) {
      char p[1024], q[1024];
      size_t n = std::min(sizeof(p), size - at);
      const auto pos = b;
      if (!a.read(p, n) || !b.read(q, n)) {
        return;
      }
      if (memcmp(p, q, n)) {
        for (size_t j = 0; j < n; ++j) {
          if (p[j] == q[j]) {
            continue;
          }
          const size_t k = at + j;
          const bool tag = first && k >= offsetof(ID, recalc) &&
                           k < offsetof(ID, recalc_after_undo_push) +
                                   sizeof(ID::recalc_after_undo_push);
          if (tag && recalc) {
            continue;
          }
          size_t offset = k, len = 1;
          const auto field = diff_member(dna, sdna, offset, len);
          if (len > 8 || offset > k || k - offset + len > size) {
            len = 1;
            offset = 0;
          }
          auto get = [&](DiffStream stream, size_t skip, size_t count) {
            char scratch[512];
            while (skip) {
              const size_t take = std::min(skip, sizeof(scratch));
              stream.read(scratch, take);
              skip -= take;
            }
            unsigned long long value = 0;
            stream.read(reinterpret_cast<char *>(&value), count);
            return value;
          };
          auto location = pos;
          location.read(q, j + 1);
          std::fprintf(stderr,
                       "UNDO_DIFF uid=%u %.*s chunk=%d %s+%zu old=%#llx new=%#llx\n",
                       now->id_session_uid,
                       int(sizeof(ID::name)),
                       name,
                       location.index,
                       field.c_str(),
                       k,
                       get(start_a, k - offset, len),
                       get(start_b, k - offset, len));
          if (!tag) {
            return;
          }
          recalc = true;
        }
      }
      at += n;
    }
  }
}

static void diagnose(const MemFileWriteData &mem, const SDNA &dna)
{
  const char *enabled = std::getenv("MIXAR_UNDO_DIFF");
  if (!enabled || strcmp(enabled, "1") || !mem.reference_memfile) {
    return;
  }
  const MemFileChunk *first = nullptr;
  bool checked = false;
  for (const MemFileChunk &chunk : mem.written_memfile->chunks) {
    if (!first || first->id_session_uid != chunk.id_session_uid) {
      first = &chunk;
      checked = false;
    }
    if (checked || !chunk.id_session_uid || chunk.is_identical) {
      continue;
    }
    checked = true;
    auto *old = mem.id_session_uid_mapping.lookup_default(chunk.id_session_uid, nullptr);
    if (old && first->size >= 32) {
      uint64_t nr;
      memcpy(&nr, first->buf + 24, 8);
      diff_id(dna, old, first, nr == 1 ? 32 : 24);
    }
  }
  std::fflush(stderr);
}

}  // namespace blender::undo_encode
