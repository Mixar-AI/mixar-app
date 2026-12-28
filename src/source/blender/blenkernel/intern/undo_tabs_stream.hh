/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private implementation of undo_tabs_partial.cc. */

namespace blender {

/** One datablock's chunks read as one byte stream. */
struct IdStream {
  const Vector<const MemFileChunk *> &chunks;
  Vector<int64_t> starts;
  int64_t size = 0;

  explicit IdStream(const Vector<const MemFileChunk *> &c) : chunks(c)
  {
    for (const MemFileChunk *chunk : c) {
      starts.append(size);
      size += int64_t(chunk->size);
    }
  }

  bool read(int64_t at, void *dst, int64_t n) const
  {
    if (at < 0 || n < 0 || at > size || n > size - at) {
      return false;
    }
    int64_t i = int64_t(std::upper_bound(starts.begin(), starts.end(), at) - starts.begin()) - 1;
    uint8_t *out = static_cast<uint8_t *>(dst);
    while (n > 0) {
      const MemFileChunk *chunk = chunks[i];
      const int64_t off = at - starts[i];
      const int64_t take = std::min<int64_t>(n, int64_t(chunk->size) - off);
      if (!chunk->buf || take <= 0) {
        return false;
      }
      memcpy(out, chunk->buf + off, size_t(take));
      out += take;
      at += take;
      n -= take;
      i++;
    }
    return true;
  }
};

/** One written block: its header and where its data starts in the stream. */
struct WrittenBlock {
  int64_t data_at;
  int32_t code;
  int32_t sdna;
  uint64_t old;
  int64_t len;
  int64_t nr;
};

/* The caller supplies one complete native header. */
static bool decode_block(
    const void *bytes, int64_t size, int64_t header, int64_t at, WrittenBlock &b)
{
  const auto *h = static_cast<const uint8_t *>(bytes);
  memcpy(&b.code, h, 4);
  memcpy(&b.old, h + 8, 8);
  if (header == 32) { /* #LargeBHead8 */
    memcpy(&b.sdna, h + 4, 4);
    memcpy(&b.len, h + 16, 8);
    memcpy(&b.nr, h + 24, 8);
  }
  else { /* #SmallBHead8 */
    int32_t len, nr;
    memcpy(&len, h + 4, 4);
    memcpy(&b.sdna, h + 16, 4);
    memcpy(&nr, h + 20, 4);
    b.len = len;
    b.nr = nr;
  }
  b.data_at = at + header;
  if (b.len < 0 || b.len > size - b.data_at) {
    return false;
  }
  return true;
}

static bool read_block(const IdStream &s, int64_t header, int64_t at, WrittenBlock &b)
{
  if (header != 24 && header != 32) {
    return false;
  }
  uint8_t h[32];
  if (!s.read(at, h, header)) {
    return false;
  }
  return decode_block(h, s.size, header, at, b);
}

inline bool parse_blocks(const IdStream &s, const int64_t header, Vector<WrittenBlock> &r_blocks)
{
  int64_t at = 0;
  while (at < s.size) {
    WrittenBlock b{};
    if (!read_block(s, header, at, b)) {
      return false;
    }
    r_blocks.append(b);
    at = b.data_at + b.len;
  }
  return true;
}

}  // namespace blender
