/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside namespace blender. Positions count only owned bytes. Borrowed
 * numeric and packed runs never contain fixups and never occupy slab space.
 * Record one word per BHead, not one relocation per pointer. No need to parse
 * the file header, guess whether raw DATA holds pointers or follow old addresses. */
struct SnapshotRemap {
  static constexpr uint64_t array_bit = uint64_t(1) << 63;
  std::vector<uint64_t> headers;
  std::shared_ptr<const dna::pointers::PointersInDNA> layouts;
  size_t copied = 0;
  bool pointer_array = false;

  /* Some blocks straddle slab boundaries and structs are not necessarily aligned.
   * These bytes can contain stale addresses. Read them ONLY as integers. */
  template<typename Stream> bool apply(Stream &stream, const std::atomic<bool> *cancel = nullptr)
  {
    constexpr size_t capacity = Stream::frame_size;
    auto transfer = [&](size_t pos, void *data, size_t bytes, bool store) {
      char *p = static_cast<char *>(data);
      while (bytes) {
        const size_t n = std::min(bytes, capacity - pos % capacity);
        char *slab = stream.slabs[pos / capacity].data.get() + pos % capacity;
        if (store) {
          memcpy(slab, p, n);
        }
        else {
          memcpy(p, slab, n);
        }
        p += n;
        pos += n;
        bytes -= n;
      }
    };
    Map<uint64_t, uint64_t> tokens;
    uint64_t next = 0;
    auto fix = [&](size_t offset) {
      uint64_t key;
      transfer(offset, &key, sizeof(key), false);
      if (key) {
        /* BLI integer hashing is identity. Both aligned heap addresses and
         * generated descriptor keys have long identical low-bit prefixes.
         * Bijective mixing changes only the private lookup, never token order. */
        key = (key ^ (key >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
        key ^= key >> 31;
        uint64_t token = tokens.lookup_or_add_cb(key, [&]() { return ++next << 4; });
        transfer(offset, &token, sizeof(token), true);
      }
    };
    for (const uint64_t entry : headers) {
      if (cancel && cancel->load(std::memory_order_relaxed)) {
        return false;
      }
      const size_t pos = size_t(entry & ~array_bit);
      if (pos > copied || sizeof(LargeBHead8) > copied - pos) {
        return false;
      }
      LargeBHead8 bh;
      transfer(pos, &bh, sizeof(bh), false);
      fix(pos + offsetof(LargeBHead8, old));
      const size_t start = pos + sizeof(bh);
      if (entry & array_bit) {
        if (bh.len < 0 || size_t(bh.len) > copied - start || bh.len % 8) {
          return false;
        }
        for (size_t i = 0; i < size_t(bh.len); i += 8) {
          fix(start + i);
        }
      }
      else if (bh.SDNAnr != 0) {
        const auto &info = layouts->get_for_struct(bh.SDNAnr);
        if (bh.nr < 0 || info.size_in_bytes <= 0 ||
            size_t(bh.nr) > (copied - start) / size_t(info.size_in_bytes) ||
            bh.nr * info.size_in_bytes != bh.len)
        {
          return false;
        }
        if (!info.pointers.is_empty()) {
          for (int64_t i = 0; i < bh.nr; i++) {
            const size_t base = start + size_t(i) * info.size_in_bytes;
            for (const auto &ptr : info.pointers) {
              fix(base + ptr.offset);
            }
          }
        }
      }
    }
    return true;
  }
};
