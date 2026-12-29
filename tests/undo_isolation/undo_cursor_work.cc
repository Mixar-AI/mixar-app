/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <optional>
#include <vector>

namespace blender {
constexpr int ID_OB = 1, ID_ME = 2, STEP_REDO = 1, ID_FLAG_LINKED_AND_PACKED = 32;
struct ID {
  int code;
  uint32_t session_uid;
  void *lib;
  int flag;
  void *next = nullptr, *prev = nullptr;
  int id_type() const
  {
    return code;
  }
};
template<typename T> struct ListBaseT {
  void *first_ = nullptr, *last_ = nullptr;
  T *last() const { return static_cast<T *>(last_); }
};
struct Object {
  ID id;
  char data[1024];
};
struct Mesh {
  ID id;
  char data[512];
};
struct BHead {
  int code, sdna;
  const void *old;
  int64_t len, nr;
};
enum class BHeadType { LargeBHead8 };
struct MemFileChunk {
  void *next;
  const char *buf;
  size_t size;
  bool is_identical, is_identical_future;
  uint32_t id_session_uid;
};
struct MemFile;
void BLO_memfile_expand(MemFile *) {}
struct MemFile {
  struct {
    MemFileChunk *head;
    MemFileChunk *first()
    {
      return head;
    }
  } chunks;
};
struct FileReader {
  int64_t (*read)(FileReader *, void *, size_t);
  void (*close)(FileReader *);
  int64_t offset;
};
struct UndoReader {
  FileReader reader;
  MemFile *memfile;
  int undo_direction;
  bool memchunk_identical;
};
template<class T> T *MEM_new(const char *)
{
  return new T;
}
template<class T> void MEM_delete(T *p)
{
  delete p;
}
int reads = 0;
std::optional<BHead> BLO_readfile_read_bhead(FileReader *file, BHeadType)
{
  ++reads;
  BHead h;
  if (file->read(file, &h, sizeof(h)) != sizeof(h))
    return {};
  return h;
}
}  // namespace blender

#include "intern/readfile_undo_cursor.hh"

using namespace blender;
int main()
{
  constexpr int n = 30000;
  std::vector<ID> nodes(n);
  for (int i = 1; i < n; ++i) {
    nodes[i - 1].next = &nodes[i];
    nodes[i].prev = &nodes[i - 1];
  }
  ListBaseT<ID> source{&nodes.front(), &nodes.back()}, destination{};
  UndoKeptSpan kept;
  // Leave the removed original in the old Main. Only two splices for 29,999 survivors.
  for (int i = 0; i < n; ++i) {
    if (i != 142) {
      kept.append(&source, &destination, &nodes[i]);
    }
  }
  kept.flush();
  assert(kept.spans == 2 && source.first_ == &nodes[142] && source.last() == source.first_);
  assert(!nodes[142].prev && !nodes[142].next);
  assert(nodes[141].next == &nodes[143] && nodes[143].prev == &nodes[141]);
  assert(destination.first_ == &nodes.front() && destination.last() == &nodes.back());
  kept.append(&source, &destination, &nodes[142]);
  kept.flush();
  assert(!source.first_ && !source.last() && nodes[142].prev == &nodes.back());
  {
    MemFileChunk tail{nullptr, "cd", 2, true, true, 3};
    MemFileChunk head{&tail, "xab", 3, false, true, 3};
    UndoRunReader reader{};
    reader.chunk = &head;
    reader.pos = 1;
    assert(reader.contains_data(3, 4, "abcd"));
    assert(!reader.contains_data(3, 4, "abce") && !reader.contains_data(3, 5));
    tail.id_session_uid = 4;
    assert(!reader.contains_data(3, 4) && reader.pos == 1 && reader.chunk == &head);
  }
  struct Record {
    BHead head;
    Object ob;
  };
  std::vector<Record> data(n);
  std::vector<MemFileChunk> chunks(2 * n);
  constexpr size_t payload = 16384;
  for (int i = 0; i < n; ++i) {
    const uint32_t uid = i + 1;
    auto &item = data[i];
    item.head = {ID_OB, 4, &item.ob, sizeof(Object), 1};
    item.ob.id = {ID_OB, uid, nullptr, 0};
    chunks[2 * i] = {
        &chunks[2 * i + 1], reinterpret_cast<char *>(&item), sizeof(item), true, false, uid};
    /* A trap: kept DATA is inaccessible. */
    chunks[2 * i + 1] = {
        i + 1 == n ? nullptr : &chunks[2 * i + 2], nullptr, payload, false, false, uid};
  }
  MemFile mem{{chunks.data()}};
  for (int direction : {-1, STEP_REDO}) {
    auto *file = UndoRunReader::create(&mem, direction);
    auto *cursor = UndoRunReader::get(file);
    auto start = std::chrono::steady_clock::now();
    BHead block;
    ID stored;
    cursor->direct_headers = true;
    cursor->verify_headers = false;
    reads = 0;
    assert(cursor->peek(BHeadType::LargeBHead8, block, stored) && !reads);
    cursor->verify_headers = true;
    assert(cursor->peek(BHeadType::LargeBHead8, block, stored) && reads == 1);
    cursor->verify_headers = false;
    int visits = 0;
    while (cursor->peek(BHeadType::LargeBHead8, block, stored)) {
      const int i = visits++;
      assert(stored.session_uid == uint32_t(i + 1));
      assert(block.old == &data[i].ob);
      assert(file->offset == int64_t(i * (sizeof(Record) + payload)));
      if (i == 142) {
        /* Declined probe, resume the original reader. */
        Record record{};
        assert(file->read(file, &record, sizeof(record)) == sizeof(record));
        assert(cursor->undo.memchunk_identical == (direction == STEP_REDO));
        assert(!memcmp(&record, &data[i], sizeof(record)));
      }
      cursor->skip_tail(stored.session_uid);
    }
    assert(visits == n && cursor->kept == n);
    assert(cursor->skipped == n * payload + (n - 1) * sizeof(Record));
    if (std::getenv("MIXAR_UNDO_PROFILE")) {
      double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() -
                                                            start)
                      .count();
      std::fprintf(stderr,
                   "UNDO_PROFILE fixture_cursor ms=%.3f kept=%d skipped_bytes=%zu\n",
                   ms,
                   visits,
                   cursor->skipped);
    }
    file->close(file);
  }
  MemFileChunk b{nullptr, "defg", 4, false, true, 4}, a{&b, "abc", 3, true, true, 4};
  mem.chunks.head = &a;
  auto *file = UndoRunReader::create(&mem, STEP_REDO);
  BHead h;
  ID stored;
  assert(!UndoRunReader::get(file)->peek(BHeadType::LargeBHead8, h, stored) && !file->offset);
  char bytes[7];
  assert(file->read(file, bytes, 7) == 7 && !memcmp(bytes, "abcdefg", 7));
  assert(!UndoRunReader::get(file)->undo.memchunk_identical);
  assert(file->read(file, bytes, 1) == 0);
  file->close(file);
}
