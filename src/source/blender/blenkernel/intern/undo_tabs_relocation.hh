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

  /* A later owner can write a pinned array inline. Keep its header and key,
   * but omit the payload from scratch only for identical whole chunks at the
   * same offsets and an exact destination pin. Never omit typed data. */
  bool compact(const IdStream &a, const IdStream &b, int h, const MemFile &target)
  {
    const auto *pins = target.shared_storage;
    if (!pins || a.chunks.size() != b.chunks.size()) {
      return false;
    }
    for (int64_t at = 0; at < a.size;) {
      WrittenBlock p{};
      if (!read_block(a, h, at, p)) {
        return false;
      }
      const auto *pin = pins->sharing_info_by_address_id.lookup_ptr(p.old);
      const bool shared = p.code == BLO_CODE_DATA && !p.sdna && p.nr == 1 && p.len > 128 * 1024 &&
                          pin && pin->sharing_info && uint64_t(pin->data) == p.old &&
                          (pins->size_by_address_id.lookup_default(p.old, 0) == size_t(p.len) ||
                           (b.chunks[0]->size >= size_t(h) + sizeof(Mesh) &&
                            read_value<int>(b.chunks[0]->buf) == ID_ME &&
                            undo_encode::face_sentinel<Mesh>(
                                b.chunks[0]->buf + h, sizeof(Mesh), p.old, size_t(p.len),
                                pins->size_by_address_id.lookup_default(p.old, SIZE_MAX))));
      const size_t start = x.size();
      const size_t n = size_t(h) + (shared ? 0 : size_t(p.len));
      if (n > undo_encode::run_limit() - start) {
        return false;
      }
      x.resize(start + n);
      y.resize(start + n);
      if (!a.read(at, x.data() + start, int64_t(n)) || !b.read(at, y.data() + start, int64_t(n))) {
        return false;
      }
      at = p.data_at + p.len;
      if (shared) {
        if (memcmp(x.data() + start, y.data() + start, n)) {
          return false;
        }
        auto i = std::lower_bound(a.starts.begin(), a.starts.end(), p.data_at) - a.starts.begin();
        for (int64_t pos = p.data_at; pos < at; ++i) {
          if (i >= a.chunks.size() || a.starts.data()[i] != pos || b.starts.data()[i] != pos) {
            return false;
          }
          const auto &left = *a.chunks.data()[i], &right = *b.chunks.data()[i];
          if (left.buf != right.buf || left.size != right.size || left.size > size_t(at - pos)) {
            return false;
          }
          pos += int64_t(left.size);
        }
        /* The compact streams retain an empty block for allocation pairing. */
        for (char *header : {x.data() + start, y.data() + start}) {
          memset(header + (h == 32 ? 16 : 4), 0, h == 32 ? 8 : 4);
        }
      }
    }
    return true;
  }

  bool load(const UndoTabReuse::Runs &runs,
            int h,
            size_t scene_ids = 0,
            const MemFile *target = nullptr,
            bool project_mesh = false)
  {
    if (!runs.source || !runs.target || (h != 24 && h != 32) ||
        runs.source->id_session_uid != runs.target->id_session_uid)
    {
      return false;
    }
    const auto left = run_chunks(runs.source), right = run_chunks(runs.target);
    const IdStream a(left), b(right);
    /* Allow a Base and collection link per live ID. Keep other runs bounded. */
    if (a.size != b.size || a.size < h) {
      return false;
    }
    const bool large = size_t(a.size) > undo_encode::run_limit(scene_ids);
    /* Medium meshes also contain inline shared arrays. Keep those chunks
     * out of both scratch vectors. An unsuccessful compact comparison
     * below the normal cap still gets the exact byte comparison. */
    const bool pinned = project_mesh && a.size > 128 * 1024;
    if (!(target && (large || pinned) && compact(a, b, h, *target))) {
      if (large) {
        return false;
      }
      /* A failed compaction may already have appended a prefix. Refill
       * without first zeroing two full buffers of private DNA. */
      auto flatten = [](const IdStream &stream, std::vector<char> &out) {
        out.clear();
        out.reserve(size_t(stream.size));
        for (const MemFileChunk *chunk : stream.chunks) {
          if (!chunk->buf || !chunk->size || chunk->size > size_t(stream.size) - out.size()) {
            return false;
          }
          out.insert(out.end(), chunk->buf, chunk->buf + chunk->size);
        }
        return out.size() == size_t(stream.size);
      };
      if (!flatten(a, x) || !flatten(b, y)) {
        return false;
      }
    }
    const int64_t size = int64_t(x.size());
    /* Decode the flat copies once. Only the address can differ in a header. */
    /* Only a Scene has a known population of many small Base records.
     * A single large mesh or key payload is still just one allocation. */
    const int64_t estimate = scene_ids ? size / 80 : std::min<int64_t>(size / 80, 4096);
    if (estimate > 1024) {
      blocks.reserve(estimate);
      data.keys.reserve(estimate);
      data.targets.reserve(estimate);
    }
    for (int64_t at = 0; at < size;) {
      WrittenBlock p{};
      if (size - at < h || !decode_block(x.data() + at, size, h, at, p) ||
          memcmp(x.data() + at, y.data() + at, 8) ||
          memcmp(x.data() + at + 16, y.data() + at + 16, size_t(h - 16)) || !p.old || p.nr <= 0)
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
               !data.add(p.old, saved, p.len ? uint64_t(p.len) : 1))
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

  template<typename Prepare> bool visit(Prepare prepare)
  {
    const SDNA &dna = *DNA_sdna_current_get();
    /* Bases have no arrays, embedded tags or other planning side effects
     * when their bytes match. A relocated allocation elsewhere can still
     * change the meaning of an identical pointer. load() marks both ranges
     * of every moved DATA block, including one-byte allocations. */
    const int base = dna::sdna_struct_id_get<Base>();
    const auto &links = pointer_offsets(base, true);
    const bool bases = blocks[0].code == ID_SCE && ids.keys.is_empty();
    const char *policy = bases ? std::getenv("MIXAR_UNDO_SPARSE_PLAN") : nullptr;
    const char *verify = bases ? std::getenv("MIXAR_UNDO_VERIFY") : nullptr;
    const bool skip = bases && !(policy && STREQ(policy, "0"));
    const bool audit = verify && STREQ(verify, "1");
    Vector<const WrittenBlock *> skipped;
    auto walk = [&](const WrittenBlock &p, int64_t at, int stride) {
      handled.clear();
      if (!prepare(p, at)) {
        return false;
      }
      for (int offset : pointer_offsets(p.sdna)) {
        if (offset < 0 || offset > stride - 8 ||
            (!handled_slot(offset) && !pointer(at + offset, data)))
        {
          return false;
        }
      }
      return true;
    };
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
      if (skip && p.sdna == base && p.nr == 1 && stride == sizeof(Base)) {
        const char *body = x.data() + p.data_at;
        auto stable = [&](int offset) {
          return offset >= 0 && offset <= stride - 8 &&
                 !data.rebound(read_value<uint64_t>(body + offset));
        };
        if (!memcmp(body, y.data() + p.data_at, sizeof(Base)) &&
            std::all_of(offsets.begin(), offsets.end(), stable) &&
            std::all_of(links.begin(), links.end(), stable))
        {
          if (audit) {
            skipped.append(&p);
          }
          continue;
        }
      }
      for (int64_t at = p.data_at; at < p.data_at + p.len; at += stride) {
        if (!walk(p, at, stride)) {
          return false;
        }
      }
    }
    /* Replay only the omitted elements. The shortcut predicts success and
     * no writes. An identical Base has no planning side effects. */
    for (const WrittenBlock *p : skipped) {
      if (!walk(*p, p->data_at, sizeof(Base)) ||
          memcmp(x.data() + p->data_at, y.data() + p->data_at, sizeof(Base)))
      {
        std::fprintf(stderr, "UNDO_BASES result=mismatch\n");
        return false;
      }
    }
    if (!skipped.is_empty()) {
      std::fprintf(stderr, "UNDO_BASES result=ok count=%d\n", int(skipped.size()));
    }
    return true;
  }

  template<typename Prepare, typename Finish> bool compare(Prepare prepare, Finish finish)
  {
    return visit(prepare) && finish() && x == y;
  }
};
