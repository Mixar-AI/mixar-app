/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Native-format fixture. The fake file stores just positions. Load into
 * fresh storage, then emit both real header layouts with instrumented pins. */
#define MIXAR_PIN_FIXTURE
#include "undo_work_scene.hh"
#include <cstdlib>

namespace blender {
struct Owner {
  mutable int users = 1;
  void add_user() const
  {
    users++;
  }
  int strong_users() const
  {
    return users;
  }
};
struct Mesh {
  ID id{32, 0, false, ID_ME};
  int vertices = 3;
};
struct AttributeArray {
  void *data;
  Owner *sharing_info;
  int64_t size = 3;
};
struct MemFileWriteData {
  MemFile *reference_memfile, *written_memfile;
  Map<uint32_t, MemFileChunk *> id_session_uid_mapping;
};
void MEM_delete(const char *data)
{
  delete[] data;
}
}  // namespace blender

#include "intern/write_undo_array.hh"
#include "intern/write_undo_oracle.hh"
#include "intern/write_undo_diff.hh"

using namespace blender;

struct Loaded {
  Mesh mesh;
  float pos[9];
  Owner owner;
  AttributeArray array{pos, &owner};
  explicit Loaded(const float (&file)[9])
  {
    memcpy(pos, file, sizeof(pos));
    strcpy(mesh.id.name, "METri");
  }

  std::vector<char> push(size_t h)
  {
    std::vector<char> bytes;
    auto block = [&](int type, int code, const auto &item) {
      const auto start = bytes.size();
      bytes.resize(start + h + sizeof(item));
      auto *data = bytes.data() + start;
      uint64_t length = sizeof(item), nr = 1, key = uint64_t(&item);
      memcpy(data, &code, 4);
      memcpy(data + 8, &key, 8);
      memcpy(data + (h == 32 ? 4 : 16), &type, 4);
      memcpy(data + (h == 32 ? 16 : 4), &length, h == 32 ? 8 : 4);
      memcpy(data + (h == 32 ? 24 : 20), &nr, h == 32 ? 8 : 4);
      memcpy(data + h, &item, length);
    };
    block(1, ID_ME, mesh);
    block(dna::sdna_struct_id_get<AttributeArray>(), 0, array);
    return bytes;
  }
};

int main()
{
  SDNA dna;
  SDNA::Struct array{0, 2, {{0, 1}, {1, 1}}};
  dna.structs.resize(sizeof(AttributeArray) + 1);
  dna.structs[sizeof(AttributeArray)] = &array;
  dna.members = {"*data", "*sharing_info"};
  dna.types = {"AttributeArray", "void"};
  dna.types_size = {int(sizeof(AttributeArray)), 0};
  dna.members_array_num = {1, 1};
  const float file[] = {0, 0, 0, 1, 0, 0, 0, 1, 0};
  for (size_t h : {24, 32}) {
    Loaded load(file);
    auto first = load.push(h);
    assert(first == load.push(h));
    Loaded copy(file);
    load.array = copy.array; /* writable RNA access after pinning */
    auto second = load.push(h);
    const size_t field = h * 2 + sizeof(Mesh);
    size_t n = 0;
    for (size_t i = 0; i < second.size(); ++i) {
      if (first[i] != second[i]) {
        assert(i >= field && i < field + 16);
        ++n;
      }
    }
    assert(n && n <= 16);
    Chunk a{nullptr, 32, first.data(), first.size()};
    char *owned = new char[second.size()];
    memcpy(owned, second.data(), second.size());
    Chunk b{nullptr, 32, owned, second.size()};
    Storage x, y;
    const uint64_t key = uint64_t(load.pos);
    x.sharing_info_by_address_id.add(key, {load.pos, &load.owner});
    y.sharing_info_by_address_id.add(uint64_t(copy.pos), {copy.pos, &copy.owner});
    x.size_by_address_id.add(key, sizeof(file));
    y.size_by_address_id.add(uint64_t(copy.pos), sizeof(file));
    MemFile previous{{&a}, &x}, current{{&b}, &y};
    current.size = second.size();
    MemFileWriteData mem{&previous, &current, {}};
    mem.id_session_uid_mapping.add(32, &a);
    undo_encode::diagnose(mem, dna);
    using namespace undo_encode;
    assert(detached_key(previous, current, a, b) == key);
    /* A single changed byte anywhere outside the two keys must win. */
    for (size_t i = 0; i < b.size; ++i) {
      owned[i] ^= 1;
      assert(!detached_key(previous, current, a, b));
      owned[i] ^= 1;
    }
    copy.pos[8] = 1;
    share_detached_positions(mem);
    assert(!b.is_identical && !a.is_identical_future && load.owner.users == 1);
    copy.pos[8] = 0;
    Chunk raw{nullptr, 32, second.data(), second.size()};
    Storage z = y;
    MemFile serial{{&raw}, &z};
    uint32_t uid = 0;
    assert(verify_detached(&previous, current, serial, uid));
    uint64_t tested = 0;
    assert(oracle_array(current, b, serial, raw, tested) && tested == key);
    copy.pos[0] = 1;
    assert(!oracle_array(current, b, serial, raw, tested));
    copy.pos[0] = 0;
    first.back() ^= 1;
    assert(!oracle_array(current, b, serial, raw, tested));
    first.back() ^= 1;
    assert(b.is_identical && a.is_identical_future && b.buf == first.data());
    assert(load.owner.users == 2 && current.size < second.size());
    assert(y.sharing_info_by_address_id.size() == 2);
    share_detached_positions(mem);
    assert(load.owner.users == 2);
  }
}
