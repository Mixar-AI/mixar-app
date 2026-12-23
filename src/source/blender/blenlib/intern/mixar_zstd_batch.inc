/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Limit scratch to one read, including when many linked libraries stay open.
 * Only the calling thread accesses the base reader, its cursor and seek table.
 * A worker sees immutable compressed bytes and one disjoint output interval.
 * ZSTD_decompress uses a private context. No work survives parallel_for. */
struct ZstdBatch {
  static constexpr size_t min_bytes = 2 << 20;
  static constexpr size_t capacity = 8 << 20;
  static constexpr int max_frames = 8;
  char *scratch = nullptr;
  bool failed = false;

  ~ZstdBatch()
  {
    MEM_SAFE_DELETE(scratch);
  }

  size_t decode(ZstdReader *zstd, int first, char *dst, size_t available)
  {
    if (failed || first == zstd->seek.cached_frame || zstd->seek.frames_num - first < 2) {
      return 0;
    }
    struct Frame {
      size_t src, compressed, out, bytes;
      bool ok;
    };
    Frame jobs[max_frames];
    const size_t *c = zstd->seek.compressed_ofs;
    const size_t *u = zstd->seek.uncompressed_ofs;
    size_t input = 0, output = 0;
    int count = 0;
    for (int i = first; i < zstd->seek.frames_num && count < max_frames; ++i) {
      if (c[i + 1] <= c[i] || u[i + 1] <= u[i]) {
        break;
      }
      const size_t compressed = c[i + 1] - c[i], bytes = u[i + 1] - u[i];
      if (compressed > capacity - input || bytes > available - output ||
          bytes > 2 * capacity - output)
      {
        break;
      }
      jobs[count++] = {input, compressed, output, bytes, false};
      input += compressed;
      output += bytes;
    }
    if (count < 2 || output < min_bytes) {
      return 0;
    }
    mixar_open::Timer batch_timer(mixar_open::ZstdBatch);
    if (!scratch) {
      scratch = MEM_new_array_uninitialized<char>(capacity, __func__);
    }
    FileReader *base = zstd->base;
    if (!scratch || base->seek(base, c[first], SEEK_SET) < 0 ||
        base->read(base, scratch, input) != int64_t(input))
    {
      failed = true;
      return 0;
    }
    const char *src = scratch;
    threading::parallel_for(IndexRange(count), 1, [&](const IndexRange range) {
      for (const int i : range) {
        Frame &job = jobs[i];
        const size_t n = ZSTD_decompress(dst + job.out, job.bytes, src + job.src, job.compressed);
        job.ok = !ZSTD_isError(n) && n == job.bytes;
      }
    });
    for (int i = 0; i < count; ++i) {
      if (!jobs[i].ok) {
        /* Replay serially from the unchanged logical cursor. Let the
         * original reader decide the valid prefix and error behavior. */
        failed = true;
        return 0;
      }
    }
    return output;
  }
};
