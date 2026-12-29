/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Exercise the production scheduler, private write-state path, publication
 * and oracle. The Linux QA scenario supplies actual Blender DNA callbacks. */
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <ranges>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace blender {
using uchar = unsigned char;
using IndexRange = std::ranges::iota_view<int64_t, int64_t>;
struct Range {
  int64_t n;
  explicit Range(int64_t n) : n(n) {}
};
template<typename T, int N = 0> struct Vector : std::vector<T> {
  void append(T v)
  {
    this->push_back(v);
  }
  bool is_empty() const
  {
    return this->empty();
  }
  auto index_range() const
  {
    return IndexRange(0, this->size());
  }
  const auto &as_span() const
  {
    return *this;
  }
  int64_t size() const
  {
    return std::vector<T>::size();
  }
};
template<typename T> struct Array : Vector<T> {
  explicit Array(int64_t n)
  {
    this->resize(n);
  }
};
template<typename K, typename V> struct Map : std::unordered_map<K, V> {
  bool add(K k, V v)
  {
    return this->emplace(k, v).second;
  }
  void add_new(K k, V v)
  {
    assert(add(k, v));
  }
  void remove(K k)
  {
    assert(this->erase(k));
  }
  V lookup_default(K k, V v) const
  {
    return this->contains(k) ? this->at(k) : v;
  }
  const V *lookup_ptr(K k) const
  {
    return this->contains(k) ? &this->at(k) : nullptr;
  }
  struct Pair {
    K key;
    V value;
  };
  auto values() const { return std::views::values(*this); }
  auto items() const
  {
    std::vector<Pair> values;
    for (auto [k, v] : *this) {
      values.push_back({k, v});
    }
    return values;
  }
};
struct Set : std::unordered_set<uint64_t> {
  void clear_and_keep_capacity()
  {
    clear();
  }
  bool add(uint64_t k)
  {
    return insert(k).second;
  }
  void remove(uint64_t k)
  {
    assert(erase(k));
  }
};
const auto ui = std::this_thread::get_id();
bool BLI_thread_is_main()
{
  return std::this_thread::get_id() == ui;
}
int BLI_task_scheduler_num_threads()
{
  return 4;
}
double BLI_time_now_seconds()
{
  return 0;
}
static int batches = 0;
namespace threading {
template<typename F> void isolate_task(F run)
{
  run();
}
template<typename F> void parallel_for(Range r, int64_t, F run)
{
  ++batches;
  std::vector<std::thread> workers;
  for (int i = 0; i < 4; ++i) {
    workers.emplace_back([&, i] { run(IndexRange(r.n * i / 4, r.n * (i + 1) / 4)); });
  }
  for (auto &worker : workers) {
    worker.join();
  }
}
}  // namespace threading
#define BLI_NOINLINE
#define STREQ(a, b) (strcmp(a, b) == 0)
template<typename T> T *MEM_new_array_uninitialized(size_t n, const char *)
{
  return new T[n];
}
template<typename T> T *MEM_new(const char *)
{
  return new T{};
}
void MEM_delete(uchar *buf)
{
  delete[] buf;
}

struct ImplicitSharingInfo {
  mutable int users = 1;
  void add_user() const
  {
    assert(BLI_thread_is_main());
    ++users;
  }
  void remove_user_and_delete_if_last() const
  {
    assert(users > 1);
    --users;
  }
  int strong_users() const
  {
    return users;
  }
};
struct UndoPin {
  uint64_t address;
  const void *data;
  const ImplicitSharingInfo *owner;
  size_t bytes;
  bool operator==(const UndoPin &) const = default;
};

struct MemFileSharedStorage {
  size_t charge = 0;
  bool pooled = false;
  Vector<UndoPin> order;
  int files = 1;
  struct Entry {
    const ImplicitSharingInfo *sharing_info;
    const void *data;
  };
  Map<uint64_t, Entry> sharing_info_by_address_id;
  Map<uint64_t, size_t> size_by_address_id;
};
struct MemFileChunk {
  void *next = nullptr, *prev = nullptr;
  const char *buf = nullptr;
  size_t size = 0;
  bool is_identical = false, is_identical_future = true;
  uint32_t id_session_uid = 0;
};
struct List {
  MemFileChunk *head = nullptr, *tail = nullptr;
  bool is_empty() const
  {
    return !head;
  }
  bool is_single() const
  {
    return head && head == tail;
  }
  MemFileChunk *first() const
  {
    return head;
  }
  MemFileChunk *last() const { return tail; }
  void clear_no_delete()
  {
    head = tail = nullptr;
  }
  struct It {
    MemFileChunk *at;
    MemFileChunk &operator*() const
    {
      return *at;
    }
    bool operator!=(It b) const
    {
      return at != b.at;
    }
    void operator++()
    {
      at = static_cast<MemFileChunk *>(at->next);
    }
  };
  It begin() const
  {
    return {head};
  }
  It end() const
  {
    return {nullptr};
  }
};
void BLI_addtail(List *list, MemFileChunk *c)
{
  if (list->tail) {
    list->tail->next = c;
  }
  else {
    list->head = c;
  }
  c->prev = list->tail;
  list->tail = c;
}
void BLI_remlink(List *list, MemFileChunk *c)
{
  auto *a = static_cast<MemFileChunk *>(c->prev), *b = static_cast<MemFileChunk *>(c->next);
  if (a) { a->next = b; } else { list->head = b; }
  if (b) { b->prev = a; } else { list->tail = a; }
}
template<typename T> T *BLI_memarena_alloc(void *) { return new T; }
struct MemFile {
  void *probe_arena = nullptr;
  List chunks;
  struct UndoHeaderPages *pages = nullptr;
  size_t size = 0;
  MemFileSharedStorage *shared_storage = nullptr;
};
void BLO_memfile_begin_probe(MemFile *) {}
void BLO_memfile_profile_step(const MemFile &) {}
void free_pages(MemFile &file);
void BLO_memfile_free(MemFile *file)
{
  free_pages(*file);
  if (file->shared_storage) {
    if (!file->shared_storage->pooled || file->shared_storage->files == 1) {
      for (auto item : file->shared_storage->sharing_info_by_address_id.items()) {
        --item.value.sharing_info->users;
      }
    }
    if (--file->shared_storage->files == 0) {
      delete file->shared_storage;
    }
  }
  while (auto *c = file->chunks.head) {
    file->chunks.head = static_cast<MemFileChunk *>(c->next);
    if (!c->is_identical) {
      delete[] c->buf;
    }
    delete c;
  }
  *file = {};
}
enum { ID_OB, ID_ME, ID_GR, ID_MA, ID_SCE };
enum { IDP_INT, IDP_ARRAY, IDP_GROUP, IDP_IDPARRAY };
struct IDProperty {
  int type = IDP_INT, subtype = 0;
  struct {
    std::vector<IDProperty> group;
  } data;
};
struct ID {
  IDProperty *properties = nullptr, *system_properties = nullptr;
  uint32_t session_uid, type;
  int id_type() const
  {
    return type;
  }
  bool lib{}, asset_data{}, library_weak_reference{}, override_library{};
  int recalc_up_to_undo_push{}, recalc_after_undo_push{};
  bool adt{}, pose{}, mpath{}, pd{}, soft{}, rigidbody_object{}, rigidbody_constraint{}, iuser{};
  List constraints, particlesystem, modifiers, shader_fx, pc_ids, exporters;
  bool preview{}, lightgroup{}, light_linking{}, lightprobe_cache{}, importer{};
  bool runtime = true;
  struct {
    bool runtime = true;
  } attribute_storage;
  struct {
    bool external{};
  } vert_data, edge_data, face_data, corner_data;
  const ImplicitSharingInfo *array = nullptr;
  int value{};
};
using Object = ID;
using Mesh = ID;
using Collection = ID;
template<typename T> T id_cast(const ID &id)
{
  return id;
}
struct WriteData {
  void *sdna{}, *debug_dst{};
  bool use_memfile = true;
  struct {
    void *sdna_pointers{};
    Set used_ids;
    uint64_t next_id_hint = 0;
  } stable_address_ids;
  struct {
    size_t used_len = 0, max_size = 256, chunk_size = 256;
    uchar *buf = nullptr;
  } buffer;
  struct {
    bool critical_error = false;
  } validation_data;
  struct {
    MemFile *written_memfile = nullptr, *reference_memfile = nullptr;
    MemFileChunk *reference_current_chunk = nullptr;
    Map<uint32_t, MemFileChunk *> id_session_uid_mapping;
  } mem;
};
using MemFileWriteData = decltype(WriteData::mem);
using uint = unsigned;
#define BLI_assert assert
void BLI_insertlinkafter(List *list, MemFileChunk *prev, MemFileChunk *node)
{
  node->prev = prev;
  node->next = prev->next;
  prev->next = node;
  if (node->next) static_cast<MemFileChunk *>(node->next)->prev = node;
  else list->tail = node;
}
template<typename T> T *MEM_new(const char *, const T &v) { return new T(v); }
template<typename T> void MEM_delete(T *p) { delete p; }
}  // namespace blender
#include "undo_header_pages.hh"
namespace blender {
void free_pages(MemFile &file) { delete file.pages; }
void BLO_memfile_expand(MemFile *file) { if (file) UndoHeaderPages::expand(*file); }
struct BlendWriter {
  WriteData *wd;
};
struct BLO_Write_IDBuffer {
  ID copy;
  BLO_Write_IDBuffer(ID &id, bool a, bool b) : copy(id)
  {
    assert(!a && !b);
  }
  ID *get()
  {
    return &copy;
  }
};
struct IDTypeInfo {
  void (*blend_write)(BlendWriter *, ID *, const void *);
};
void callback(BlendWriter *, ID *, const void *);
const IDTypeInfo *BKE_idtype_get_info_from_id(ID *)
{
  static IDTypeInfo type{callback};
  return &type;
}
uint64_t get_stable_pointer_hint_for_id(const ID &id, bool)
{
  return uint64_t(id.session_uid) << 20;
}
uint64_t stable_id_from_hint(uint64_t hint)
{
  return hint << 4;
}
static uint64_t get_address_id_int(WriteData &, const void *p)
{
  return uint64_t(p);
}
void mywrite_id_begin(WriteData *wd, ID *id)
{
  wd->stable_address_ids.next_id_hint = get_stable_pointer_hint_for_id(*id, true);
}
void mywrite_id_end(WriteData *, ID *) {}
void write_id(WriteData *, ID *);
struct Main {
  Vector<ID *> ids;
};
bool write_file_handle(
    Main *, void *, const char *, MemFile *, MemFile *, int, bool, void *, void *);

}  // namespace blender
