/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Compare immutable runs in writer order. Each allocation is identified
 * by position, never by searching for similar content. Check unchanged
 * slots too: the same integer can name a different block after a swap. */
struct DataPairs {
  Map<uint64_t, uint64_t> keys;
  Set<uint64_t> targets;

  bool add(uint64_t a, uint64_t b)
  {
    return a && b && keys.add(a, b) && targets.add(b);
  }

  bool rebound(uint64_t key) const
  {
    const auto *to = keys.lookup_ptr(key);
    return to && *to != key && targets.contains(key);
  }

  bool matches(uint64_t a, uint64_t b) const
  {
    if (const uint64_t *mapped = keys.lookup_ptr(a)) {
      return b == *mapped;
    }
    return a == b && !targets.contains(b);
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
  Vector<WrittenBlock> blocks;
  std::vector<char> x, y;

  bool load(const UndoTabReuse::Runs &runs, int h, const DataPairs &ids)
  {
    const auto left = run_chunks(runs.source), right = run_chunks(runs.target);
    const IdStream a(left), b(right);
    if (a.size != b.size || a.size < h || a.size > (8 << 20) ||
        runs.source->id_session_uid != runs.target->id_session_uid || !parse_blocks(a, h, blocks))
    {
      return false;
    }
    x.resize(a.size);
    y.resize(b.size);
    if (!a.read(0, x.data(), a.size) || !b.read(0, y.data(), b.size)) {
      return false;
    }
    for (const WrittenBlock &p : blocks) {
      const int64_t at = p.data_at - h;
      WrittenBlock q{};
      if (!read_block(b, h, at, q) || p.code != q.code || p.sdna != q.sdna || p.len != q.len ||
          p.nr != q.nr || !p.old || !q.old || p.nr <= 0)
      {
        return false;
      }
      if (!at) {
        if (p.code == BLO_CODE_DATA || p.len < int64_t(sizeof(ID)) || p.nr != 1 ||
            !ids.matches(p.old, q.old))
        {
          return false;
        }
      }
      else if (p.code != BLO_CODE_DATA || p.old == blocks[0].old ||
               q.old == read_value<uint64_t>(y.data() + 8) || !data.add(p.old, q.old))
      {
        return false;
      }
      else if (struct_is_id(p.sdna)) {
        /* Embedded IDs must also retain their session identity. An
         * enclosing ID can be recreated with a new embedded tree. */
        if (p.nr != 1 || p.len < int64_t(sizeof(ID)) ||
            !read_value<uint32_t>(x.data() + p.data_at + offsetof(ID, session_uid)) ||
            memcmp(x.data() + p.data_at + offsetof(ID, session_uid),
                   y.data() + q.data_at + offsetof(ID, session_uid),
                   sizeof(uint32_t)))
        {
          return false;
        }
      }
      memcpy(x.data() + at + 8, &q.old, 8);
    }
    memcpy(x.data() + h + recalc_begin, y.data() + h + recalc_begin, recalc_end - recalc_begin);
    return true;
  }

  bool pointer(int64_t at, const DataPairs &pairs)
  {
    const uint64_t a = read_value<uint64_t>(x.data() + at);
    const uint64_t b = read_value<uint64_t>(y.data() + at);
    if (!pairs.matches(a, b)) {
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
        if (!prepare(p, at)) {
          return false;
        }
        for (int offset : offsets) {
          if (offset < 0 || offset > stride - 8 || !pointer(at + offset, data)) {
            return false;
          }
        }
      }
    }
    return finish() && x == y;
  }
};
