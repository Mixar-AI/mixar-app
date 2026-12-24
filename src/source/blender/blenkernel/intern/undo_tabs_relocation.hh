/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Compare immutable runs in writer order. Each allocation is identified
 * by position, never by searching for similar content. Check unchanged
 * slots too: the same integer can name a different block after a swap. */
struct DataPairs {
  Map<uint64_t, uint64_t> keys;
  Set<uint64_t> targets;

  /* One bit per eight bytes, rounded outwards. Only moved ranges matter.
   * Include both address spaces, even when just one contains the token. */
  Map<uint64_t, uint64_t> moved;

  void mark(uint64_t start, uint64_t len)
  {
    const uint64_t end = (start + len - 1) >> 3;
    for (uint64_t i = start >> 3; i <= end; i = (i | 63) + 1) {
      const uint64_t last = std::min(end, i | 63);
      const uint64_t bits = (UINT64_MAX << (i & 63)) & (UINT64_MAX >> (63 - (last & 63)));
      moved.lookup_or_add_default(i >> 6) |= bits;
    }
  }

  bool add(uint64_t a, uint64_t b, uint64_t len = 0)
  {
    if (!a || !b || !keys.add(a, b) || !targets.add(b)) {
      return false;
    }
    if (a != b && len) {
      if (len - 1 > UINT64_MAX - std::max(a, b)) {
        return false;
      }
      mark(a, len);
      mark(b, len);
    }
    return true;
  }

  bool rebound(uint64_t key) const
  {
    return key && !moved.is_empty() &&
           (moved.lookup_default(key >> 9, 0) & (uint64_t(1) << ((key >> 3) & 63)));
  }

  bool matches(uint64_t a, uint64_t b) const
  {
    if (!a || !b) {
      return a == b;
    }
    if (const uint64_t *mapped = keys.lookup_ptr(a)) {
      return b == *mapped;
    }
    return a == b && !targets.contains(b) && !rebound(a);
  }
};

template<typename T> static T read_value(const char *at)
{
  T value;
  memcpy(&value, at, sizeof(value));
  return value;
}

/* Neither the live probe nor the target can be used as scratch: a
 * refused move still needs the original bytes for the native reader. */
struct RunComparison {
  DataPairs data;
  const DataPairs &ids;
  Vector<WrittenBlock> blocks;
  std::vector<char> x, y;
  /* Exact offsets in the current element only. A translated ID or copied
   * reader cache already contains a target token, not a live DATA key. */
  Vector<int> handled;

  bool handled_slot(int offset) const
  {
    return std::find(handled.begin(), handled.end(), offset) != handled.end();
  }

  explicit RunComparison(const DataPairs &ids) : ids(ids) {}

  bool load(const UndoTabReuse::Runs &runs, int h, size_t scene_ids = 0)
  {
    if (!runs.source || !runs.target || (h != 24 && h != 32) ||
        runs.source->id_session_uid != runs.target->id_session_uid)
    {
      return false;
    }
    const auto left = run_chunks(runs.source), right = run_chunks(runs.target);
    const IdStream a(left), b(right);
    /* Allow a Base and collection link per live ID. Keep other runs bounded. */
    if (a.size != b.size || a.size < h || size_t(a.size) > undo_encode::run_limit(scene_ids)) {
      return false;
    }
    x.resize(a.size);
    y.resize(b.size);
    if (!a.read(0, x.data(), a.size) || !b.read(0, y.data(), b.size)) {
      return false;
    }
    /* Decode the flat copies once. Only the address can differ in a header. */
    const int64_t estimate = a.size / 80;
    if (estimate > 1024) {
      blocks.reserve(estimate);
      data.keys.reserve(estimate);
      data.targets.reserve(estimate);
    }
    for (int64_t at = 0; at < a.size;) {
      WrittenBlock p{};
      if (a.size - at < h || !decode_block(x.data() + at, a.size, h, at, p) ||
          memcmp(x.data() + at, y.data() + at, 8) ||
          memcmp(x.data() + at + 16, y.data() + at + 16, h - 16) || !p.old || p.nr <= 0)
      {
        return false;
      }
      const uint64_t saved = read_value<uint64_t>(y.data() + at + 8);
      if (!saved) {
        return false;
      }
      if (!at) {
        if (p.code == BLO_CODE_DATA || p.len < int64_t(sizeof(ID)) || p.nr != 1 ||
            !ids.matches(p.old, saved))
        {
          return false;
        }
      }
      else if (p.code != BLO_CODE_DATA || p.old == blocks[0].old ||
               saved == read_value<uint64_t>(y.data() + 8) ||
               !data.add(p.old, saved, p.len ? p.len : 1))
      {
        return false;
      }
      else if (struct_is_id(p.sdna)) {
        /* Embedded IDs must also retain their session identity. An
         * enclosing ID can be recreated with a new embedded tree. */
        if (p.nr != 1 || p.len < int64_t(sizeof(ID)) ||
            !read_value<uint32_t>(x.data() + p.data_at + offsetof(ID, session_uid)) ||
            memcmp(x.data() + p.data_at + offsetof(ID, session_uid),
                   y.data() + p.data_at + offsetof(ID, session_uid),
                   sizeof(uint32_t)))
        {
          return false;
        }
      }
      memcpy(x.data() + at + 8, &saved, 8);
      blocks.append(p);
      at = p.data_at + p.len;
    }
    memcpy(x.data() + h + recalc_begin, y.data() + h + recalc_begin, recalc_end - recalc_begin);
    return true;
  }

  int64_t failed = -1;
  bool pointer(int64_t at, const DataPairs &pairs)
  {
    const uint64_t a = read_value<uint64_t>(x.data() + at);
    const uint64_t b = read_value<uint64_t>(y.data() + at);
    if (!a && !b) {
      return true;
    }
    if (!pairs.matches(a, b) || (a == b && (&pairs == &data ? ids.rebound(a) : data.rebound(a)))) {
      failed = at;
      return false;
    }
    memcpy(x.data() + at, &b, 8);
    return true;
  }

  template<typename Prepare, typename Finish> bool compare(Prepare prepare, Finish finish)
  {
    const SDNA &dna = *DNA_sdna_current_get();
    for (const WrittenBlock &p : blocks) {
      if (!p.sdna) {
        continue;
      }
      if (p.sdna < 0 || p.sdna >= dna.structs.size() || p.nr <= 0) {
        return false;
      }
      const int stride = dna.types_size[dna.structs[p.sdna]->type_index];
      if (stride <= 0 || p.len % stride || p.len / stride != p.nr) {
        return false;
      }
      const auto &offsets = pointer_offsets(p.sdna);
      for (int64_t at = p.data_at; at < p.data_at + p.len; at += stride) {
        handled.clear();
        if (!prepare(p, at)) {
          return false;
        }
        for (int offset : offsets) {
          if (offset < 0 || offset > stride - 8 ||
              (!handled_slot(offset) && !pointer(at + offset, data)))
          {
            return false;
          }
        }
      }
    }
    return finish() && x == y;
  }
};
