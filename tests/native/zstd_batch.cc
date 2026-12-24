/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <vector>
#include <zstd.h>

namespace blender {
using off64_t = int64_t;
struct FileReader {
  int64_t (*read)(FileReader *, void *, size_t);
  off64_t (*seek)(FileReader *, off64_t, int);
  void (*close)(FileReader *);
  off64_t offset;
};
template<class T> T *MEM_new_array_uninitialized(size_t size, const char *)
{
  return static_cast<T *>(malloc(size * sizeof(T)));
}
template<class T> T *MEM_new_zeroed(const char *)
{
  return static_cast<T *>(calloc(1, sizeof(T)));
}
template<class T> void MEM_delete(const T *p)
{
  free(const_cast<T *>(p));
}
#define MEM_SAFE_DELETE(pointer) \
  do { \
    MEM_delete(pointer); \
    pointer = nullptr; \
  } while (0)
struct IndexRange {
  int first = 0, last;
  IndexRange(int n) : last(n) {}
  IndexRange(int i, int j) : first(i), last(j) {}
  struct It {
    int i;
    int operator*() const
    {
      return i;
    }
    void operator++()
    {
      ++i;
    }
    bool operator!=(It b) const
    {
      return i != b.i;
    }
  };
  It begin() const
  {
    return {first};
  }
  It end() const
  {
    return {last};
  }
};
int frames = 0, reads = 0;
namespace threading {
template<class F> void parallel_for(IndexRange range, int, F fn)
{
  assert(range.last <= 8);
  frames += range.last;
  std::vector<std::thread> workers;
  for (int i : range)
    workers.emplace_back([=] { fn(IndexRange(i, i + 1)); });
  for (auto &t : workers)
    t.join();
}
}  // namespace threading
}  // namespace blender
#include "filereader_zstd.cc"
using namespace blender;
static std::vector<char> file;
static const auto owner = std::this_thread::get_id();
static bool short_read = false;
static int64_t read_bytes(FileReader *f, void *p, size_t n)
{
  assert(std::this_thread::get_id() == owner);
  ++reads;
  assert(n <= 8 * 1024 * 1024);
  if (short_read) {
    short_read = false;
    --n;
  }
  n = std::min(n, file.size() - size_t(f->offset));
  memcpy(p, file.data() + f->offset, n);
  f->offset += n;
  return n;
}
static int64_t seek_bytes(FileReader *f, int64_t n, int whence)
{
  assert(std::this_thread::get_id() == owner);
  if (whence == SEEK_END)
    n += file.size();
  if (whence == SEEK_CUR)
    n += f->offset;
  if (n < 0 || size_t(n) > file.size())
    return -1;
  return f->offset = n;
}
static void append32(uint32_t v)
{
  for (int i = 0; i < 4; i++)
    file.push_back(char(v >> (8 * i)));
}
int main()
{
  mixar_open::profile.enabled = true;
  mixar_open::profile.pending_view = true;
  {
    mixar_open::FirstView view;
    assert(mixar_open::profile.in_view);
    std::thread worker(
        [] { assert(!mixar_open::profile.enabled && !mixar_open::profile.in_view); });
    worker.join();
  }
  mixar_open::FirstView later;
  assert(!mixar_open::profile.in_view && mixar_open::profile.seconds[mixar_open::View] == 1);
  constexpr int bytes = 1 << 20, count = 13;
  std::vector<char> plain(count * bytes), out(plain.size() + 32, 42);
  std::vector<uint32_t> sizes;
  /* Frame headers make eight incompressible frames exceed the scratch cap. */
  uint32_t state = 17;
  for (char &c : plain) {
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    c = char(state);
  }
  for (int i = 0; i < count; ++i) {
    const size_t pos = file.size();
    file.resize(pos + ZSTD_compressBound(bytes));
    size_t n = ZSTD_compress(
        file.data() + pos, file.size() - pos, plain.data() + i * bytes, bytes, 1);
    assert(!ZSTD_isError(n));
    sizes.push_back(n);
    file.resize(pos + n);
  }
  append32(0x184D2A5E);
  append32(count * 8 + 9);
  for (auto n : sizes) {
    append32(n);
    append32(bytes);
  }
  append32(count);
  file.push_back(0);
  append32(0x8F92EAB1);
  FileReader raw{read_bytes, seek_bytes, [](FileReader *) {}, 0};
  auto *f = BLI_filereader_new_zstd(&raw);
  assert(f->seek);
  reads = 0;
  assert(f->read(f, out.data(), plain.size()) == int64_t(plain.size()));
  assert(frames == count && reads == 2);
  assert(mixar_open::profile.seconds[mixar_open::ZstdBatch] == 2);
  assert(mixar_open::profile.seconds[mixar_open::ZstdSerial] == 0);
  assert(std::equal(plain.begin(), plain.end(), out.begin()) && out.back() == 42);
  assert(f->seek(f, 17, SEEK_SET) == 17);
  assert(f->read(f, out.data(), 12) == 12 && frames == count);
  assert(f->read(f, out.data(), plain.size() - 59) == int64_t(plain.size() - 59));
  assert(std::equal(plain.begin() + 29, plain.end() - 30, out.begin()));
  assert(f->read(f, out.data(), 256) == 30);
  f->close(f);

  f = BLI_filereader_new_zstd(&raw);
  short_read = true;
  frames = 0;
  assert(f->read(f, out.data(), plain.size()) == int64_t(plain.size()));
  assert(!short_read && frames == 0 && std::equal(plain.begin(), plain.end(), out.begin()));
  f->close(f);

  // Ordinary readers, including library/asset handles, never create a pool.
  f = BLI_filereader_new_zstd(&raw);
  for (int i = 0; i < 6; ++i) {
    assert(f->seek(f, i * bytes, SEEK_SET) == i * bytes && f->read(f, out.data(), 1) == 1);
  }
  assert(!reinterpret_cast<ZstdReader *>(f)->ahead);
  f->close(f);

  mixar_open::opening_document = true;
  for (int pass = 0; pass < 4; ++pass) {
    f = BLI_filereader_new_zstd(&raw);
    auto &reader = *reinterpret_cast<ZstdReader *>(f);
    auto sample = [&](int frame) {
      assert(f->seek(f, frame * bytes + 31, SEEK_SET) == frame * bytes + 31);
      assert(f->read(f, out.data(), 32) == 32);
      assert(!memcmp(out.data(), plain.data() + frame * bytes + 31, 32));
    };
    sample(0);
    assert(!reader.ahead);
    sample(1);
    assert(reader.ahead && reader.ahead->contains(2) && reader.ahead->contains(5));
    assert(!reader.ahead->contains(6));
    if (pass != 0) {
      const double serial = mixar_open::profile.seconds[mixar_open::ZstdSerial];
      for (int i = 2; i < count; ++i) {
        sample(i);
      }
      assert(mixar_open::profile.seconds[mixar_open::ZstdSerial] == serial);
      sample(0);
      sample(1);
      sample(11);
      sample(2);
      sample(3);
      assert(f->seek(f, 0, SEEK_SET) == 0);
      assert(f->read(f, out.data(), plain.size()) == int64_t(plain.size()));
      assert(std::equal(plain.begin(), plain.end(), out.begin()));
    }
    f->close(f);
  }
  // A short speculative read cannot consume the logical cursor or drop the wanted frame.
  f = BLI_filereader_new_zstd(&raw);
  assert(f->read(f, out.data(), bytes) == bytes);
  short_read = true;
  assert(f->read(f, out.data() + bytes, bytes) == bytes && !short_read);
  assert(f->read(f, out.data() + 2 * bytes, bytes) == bytes);
  assert(f->offset == 3 * bytes && !memcmp(out.data(), plain.data(), 3 * bytes));
  f->close(f);
  file[sizes[0] + sizes[1]] ^= 1;
  f = BLI_filereader_new_zstd(&raw);
  assert(f->read(f, out.data(), bytes) == bytes);
  assert(f->read(f, out.data(), bytes) == bytes);
  assert(f->read(f, out.data(), 4) == 0 && f->offset == 2 * bytes);
  assert(f->seek(f, 3 * bytes, SEEK_SET) == 3 * bytes && f->read(f, out.data(), 1) == 1);
  f->close(f);
  mixar_open::opening_document = false;
  f = BLI_filereader_new_zstd(&raw);
  assert(f->read(f, out.data(), plain.size()) == 2 * bytes);
  assert(f->offset == 2 * bytes && f->read(f, out.data(), 1) == 0);
  assert(f->seek(f, bytes, SEEK_SET) == bytes && f->read(f, out.data(), 1) == 1 && out[0] == plain[bytes]);
  f->close(f);
}
