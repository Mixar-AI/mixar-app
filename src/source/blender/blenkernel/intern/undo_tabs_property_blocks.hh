/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <vector>

namespace blender::undo_tabs {

/* Locate precisely the two DATA subtrees emitted by BKE_id_blend_write.
 * Never follow a recorded address. It is only a key into the current ID run.
 * The actual allocations, map fixups and UI data use Blender's direct linker.
 * In particular the block after an array may itself be unrelated raw data. */
struct PropertySlice {
  const IdStream &stream;
  int64_t header;
  int64_t begin = 0, end = 0;
  IDProperty *custom = nullptr, *system = nullptr;
  struct Block : WrittenBlock {
    int group_count = 0;
  };
  std::vector<Block> blocks;
  bool has_links = false;
  std::string error;

  PropertySlice(const IdStream &s, int64_t h) : stream(s), header(h) {}

  bool take(const void *key, int64_t bytes, int64_t &offset)
  {
    WrittenBlock b{};
    if (!key || !read_block(stream, header, end, b) || b.old != uint64_t(key) || b.len != bytes) {
      return false;
    }
    offset = b.data_at;
    end = b.data_at + b.len;
    blocks.push_back({b});
    return true;
  }

  bool tree(const void *key, int depth, int64_t inline_at = -1, IDProperty **next = nullptr)
  {
    IDProperty p{};
    if (depth > 128 || (inline_at < 0 && !take(key, sizeof(p), inline_at)) ||
        !stream.read(inline_at, &p, sizeof(p)) || p.len < 0)
    {
      return false;
    }
    if (depth == 0 && (p.type != IDP_GROUP || p.ui_data)) {
      return false;
    }
    if (next) {
      *next = p.next;
    }
    if (!memchr(p.name, 0, sizeof(p.name))) {
      return false;
    }
    error = p.name;
    const void *ptr = p.data.pointer;
    int64_t start = 0;
    switch (p.type) {
      case IDP_GROUP: {
        IDProperty *child = p.data.group.first();
        while (child) {
          if (!tree(child, depth + 1, -1, &child)) {
            if (depth && p.name[0]) {
              error = std::string(p.name) + "." + error;
            }
            return false;
          }
        }
        break;
      }
      case IDP_IDPARRAY:
        if (p.len && !take(ptr, int64_t(p.len) * sizeof(p), start)) {
          return false;
        }
        for (int i = 0; i < p.len; ++i) {
          if (!tree(nullptr, depth + 1, start + int64_t(i) * sizeof(p))) {
            error = std::string(p.name) + "[" + std::to_string(i) + "]." + error;
            return false;
          }
        }
        break;
      case IDP_ARRAY:
      case IDP_STRING: {
        int64_t stride = 1;
        if (p.type == IDP_ARRAY) {
          switch (p.subtype) {
            case IDP_GROUP:
              stride = sizeof(void *);
              break;
            case IDP_DOUBLE:
              stride = 8;
              break;
            case IDP_BOOLEAN:
              break;
            case IDP_INT:
            case IDP_FLOAT:
              stride = 4;
              break;
            default:
              return false;
          }
        }
        if (p.len && !take(ptr, p.len * stride, start)) {
          return false;
        }
        if (p.type == IDP_ARRAY && p.subtype == IDP_GROUP && p.len) {
          blocks.back().group_count = p.len;
          for (int i = 0; i < p.len; ++i) {
            void *item;
            if (!stream.read(start + int64_t(i) * stride, &item, sizeof(item)) ||
                !tree(item, depth + 1))
            {
              return false;
            }
          }
        }
        break;
      }
      case IDP_ID:
        has_links |= ptr != nullptr;
        break;
      case IDP_INT:
      case IDP_FLOAT:
      case IDP_DOUBLE:
      case IDP_BOOLEAN:
        break;
      default:
        return false;
    }
    if (p.ui_data) {
      /* write_ui_data emits description, defaults, enum items and strings
       * before the typed UI struct. Consume through its exact old key. */
      WrittenBlock ui{};
      do {
        if (!read_block(stream, header, end, ui) || !ui.old || !ui.len) {
          return false;
        }
        end = ui.data_at + ui.len;
        blocks.push_back({ui});
      } while (ui.old != uint64_t(p.ui_data));
    }
    return true;
  }

  bool locate(const char *dna, size_t size)
  {
    memcpy(&custom, dna + offsetof(ID, properties), sizeof(custom));
    memcpy(&system, dna + offsetof(ID, system_properties), sizeof(system));
    return locate_roots(header + int64_t(size));
  }

  bool locate_roots(int64_t start)
  {
    begin = start;
    if (custom || system) {
      const uint64_t root = uint64_t(custom ? custom : system);
      WrittenBlock b{};
      for (;;) {
        if (!read_block(stream, header, begin, b)) {
          return false;
        }
        if (b.old == root) {
          break;
        }
        begin = b.data_at + b.len;
      }
    }
    end = begin;
    return (!custom || tree(custom, 0)) && (!system || tree(system, 0));
  }

  /* Both inputs were written by IDP_BlendWrite. Compare their complete
   * substreams, including array payloads and UI data split across chunks. */
  bool equals(const PropertySlice &other) const
  {
    if (custom != other.custom || system != other.system || end - begin != other.end - other.begin) {
      return false;
    }
    for (int64_t i = 0; i < end - begin; i += 1024) {
      char a[1024], b[1024];
      const int64_t n = std::min<int64_t>(sizeof(a), end - begin - i);
      if (!stream.read(begin + i, a, n) || !other.stream.read(other.begin + i, b, n) ||
          memcmp(a, b, size_t(n))) {
        return false;
      }
    }
    return true;
  }

  bool decode(IDProperty *&a, IDProperty *&b) const
  {
    if (blocks.empty()) {
      return true;
    }
    Vector<UndoPropertyBlock> copies;
    for (const Block &block : blocks) {
      void *data = MEM_new_uninitialized(size_t(block.len), "undo property DATA");
      if (!stream.read(block.data_at, data, block.len)) {
        MEM_delete_void(data);
        for (const auto &copy : copies) {
          MEM_delete_void(copy.data);
        }
        return false;
      }
      copies.append(
          {reinterpret_cast<const void *>(block.old), data, block.len, block.group_count});
    }
    a = custom;
    b = system;
    return BLO_undo_read_properties(copies, &a, &b);
  }
};

/* Pair slices on logical offsets, including arbitrary changes in property
 * length. Only copy the first DNA struct. Base arrays, animation, packed
 * sources and every other DATA byte remain borrowed and fully compared. */
struct StrippedRun {
  std::vector<char> head;
  std::vector<MemFileChunk> parts;
  struct Range {
    int64_t begin, end;
    bool zero;
  };
  std::vector<Range> ranges;
  size_t index = 0, range = 0;
  int64_t at = 0;

  void start(const PropertySlice &slice, size_t size)
  {
    head.resize(slice.header + size);
    const auto &first = *slice.stream.chunks[0];
    memcpy(head.data(), first.buf, head.size());
    memset(head.data() + slice.header + offsetof(ID, properties), 0, sizeof(ID::properties));
    memset(head.data() + slice.header + offsetof(ID, system_properties),
           0,
           sizeof(ID::system_properties));
    append(first, head.data(), head.size());
    at = int64_t(head.size());
  }

  void append(const MemFileChunk &first, const char *buf, size_t n)
  {
    MemFileChunk c{};
    c.id_session_uid = first.id_session_uid;
    c.buf = buf;
    c.size = n;
    parts.push_back(c);
  }

  const char *span(const PropertySlice &slice, int64_t &n)
  {
    const auto &s = slice.stream;
    if (at == slice.begin) {
      at = slice.end;
    }
    while (range < ranges.size()) {
      const Range &r = ranges[range];
      if (at < r.begin) {
        n = std::min(n, r.begin - at);
        break;
      }
      if (at < r.end && r.zero) {
        static constexpr char zero[sizeof(void *)] = {};
        n = std::min(n, r.end - at);
        return zero;
      }
      at = std::max(at, r.end);
      ++range;
    }
    if (at >= s.size) {
      return nullptr;
    }
    while (int64_t(index + 1) < s.chunks.size() && s.starts[index + 1] <= at) {
      index++;
    }
    const auto *chunk = s.chunks[index];
    const int64_t local = at - s.starts[index];
    n = std::min(n, int64_t(chunk->size) - local);
    if (at < slice.begin) {
      n = std::min(n, slice.begin - at);
    }
    return chunk->buf + local;
  }

  const MemFileChunk *link()
  {
    for (size_t i = 1; i < parts.size(); ++i) {
      parts[i - 1].next = &parts[i];
    }
    return parts.data();
  }
};

static bool strip_pair(
    const PropertySlice &a, const PropertySlice &b, size_t size, StrippedRun &x, StrippedRun &y)
{
  x.start(a, size);
  y.start(b, size);
  for (;;) {
    int64_t n = INT64_MAX;
    const char *p = x.span(a, n), *q = y.span(b, n);
    if (!p || !q || n <= 0) {
      return !p && !q;
    }
    x.append(*a.stream.chunks[0], p, size_t(n));
    y.append(*b.stream.chunks[0], q, size_t(n));
    x.at += n;
    y.at += n;
  }
}

}  // namespace blender::undo_tabs
