// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: GPL-2.0-or-later

#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
#include <zstd.h>

#include "BLI_filereader.hh"

using namespace blender;

static FileReaderReadFn raw_read;
static int64_t failure;
static off64_t fail_at;

static int64_t read_with_failure(FileReader *file, void *dst, size_t size)
{
  /* Even if the buffer happens to hold valid data, the read result is authoritative. */
  const bool fail = file->offset == fail_at;
  const int64_t count = raw_read(file, dst, size);
  return fail ? failure : count;
}

int main()
{
  std::vector<char> bytes;
  auto append_u32 = [&](uint32_t n) {
    for (int i = 0; i < 4; ++i) {
      bytes.push_back(char(n >> (8 * i)));
    }
  };
  auto frame = [&](const char *data) {
    char buffer[128];
    const size_t n = ZSTD_compress(buffer, sizeof(buffer), data, 4, 1);
    assert(!ZSTD_isError(n));
    bytes.insert(bytes.end(), buffer, buffer + n);
    return n;
  };
  const size_t first = frame("abcd");
  const size_t second = frame("efgh");
  append_u32(0x184D2A5E);
  append_u32(25);
  append_u32(first);
  append_u32(4);
  append_u32(second);
  append_u32(4);
  append_u32(2);
  bytes.push_back(0);
  append_u32(0x8F92EAB1);

  FileReader *base = BLI_filereader_new_memory(bytes.data(), bytes.size());
  FileReader *file = BLI_filereader_new_zstd(base);
  assert(file && file->seek);
  raw_read = base->read;
  base->read = read_with_failure;
  fail_at = first;
  char dst[8] = {};
  for (int error : {-1, 1}) {
    failure = error;
    assert(file->seek(file, 2, SEEK_SET) == 2);
    assert(file->read(file, dst, 5) == 2);
    assert(file->offset == 4 && !memcmp(dst, "cd", 2) && dst[2] == 0);
    /* A failed frame replacement must not leave a false cache hit. */
    assert(file->seek(file, 0, SEEK_SET) == 0);
    assert(file->read(file, dst, 2) == 2 && !memcmp(dst, "ab", 2));
  }
  base->read = raw_read;
  assert(file->seek(file, INT64_MAX, SEEK_CUR) == -1 && file->offset == 2);
  assert(file->read(file, nullptr, 4) == 0 && file->offset == 2);
  assert(file->read(file, dst, sizeof(dst)) == 6 && !memcmp(dst, "cdefgh", 6));
  assert(file->read(file, dst, 1) == 0);
  file->close(file);

  /* A damaged payload with an intact index stops at the last good byte. */
  bytes[first] ^= 1;
  file = BLI_filereader_new_zstd(BLI_filereader_new_memory(bytes.data(), bytes.size()));
  assert(file && file->seek);
  assert(file->read(file, dst, sizeof(dst)) == 4 && !memcmp(dst, "abcd", 4));
  assert(file->offset == 4 && file->read(file, dst, 1) == 0);
  assert(file->seek(file, -8, SEEK_END) == 0 && file->read(file, dst, 4) == 4);
  file->close(file);
  bytes[first] ^= 1;

  /* Impossible frame boundaries with an intact payload and matching total.
   * The optional table must be ignored, as for a non-seekable stream. */
  const size_t entries = first + second + 8;
  bytes[entries] = 1;
  bytes[entries + 8] = char(first + second - 1);
  file = BLI_filereader_new_zstd(BLI_filereader_new_memory(bytes.data(), bytes.size()));
  assert(file && !file->seek);
  /* A failed block allocation must not reach the decompressor on this path either. */
  assert(file->read(file, nullptr, 4) == 0 && file->offset == 0);
  assert(file->read(file, dst, sizeof(dst)) == 8 && !memcmp(dst, "abcdefgh", 8));
  assert(file->read(file, dst, 1) == 0);
  assert(file->read(file, dst, 1) == 0);
  file->close(file);
}
