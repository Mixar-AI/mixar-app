/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Supply the fields used by the production undo headers. */
#include <algorithm>
#include <cassert>
#include <ranges>
#include <cstddef>
#include <cstdint>
#include <set>
#include <cstring>
#include <memory>
#include <unordered_map>
#include <array>
#include <vector>
#include <string>
#include <cstdio>

namespace blender {
template<typename T> struct Vector : std::vector<T> {
  using std::vector<T>::operator=;
  bool is_empty() const
  {
    return this->empty();
  }
  void append(T x)
  {
    this->push_back(x);
  }
  int64_t size() const
  {
    return int64_t(std::vector<T>::size());
  }
  auto index_range() const
  {
    return std::views::iota(int64_t(0), size());
  }
};
template<typename T> struct Set : std::set<T> {
  void reserve(int64_t) {}
  bool is_empty() const
  {
    return this->empty();
  }
  bool add(T value)
  {
    return this->insert(value).second;
  }
};
template<typename K, typename V> struct Map {
  std::unordered_map<K, V> data;
  void reserve(int64_t count)
  {
    data.reserve(count);
  }
  V &lookup_or_add_default(K k)
  {
    return data[k];
  }
  bool contains(K k) const
  {
    return data.contains(k);
  }
  int64_t size() const
  {
    return int64_t(data.size());
  }
  V *lookup_ptr(K k)
  {
    return contains(k) ? &data.at(k) : nullptr;
  }
  const V *lookup_ptr(K k) const
  {
    return contains(k) ? &data.at(k) : nullptr;
  }
  bool is_empty() const
  {
    return data.empty();
  }
  void remove(K k)
  {
    data.erase(k);
  }
  bool add(K k, V v)
  {
    return data.emplace(k, v).second;
  }
  void add_overwrite(K k, V v)
  {
    data[k] = v;
  }
  void add_new(K k, V v)
  {
    assert(add(k, v));
  }
  const V &lookup(K k) const
  {
    return data.at(k);
  }
  V lookup_default(K k, V v) const
  {
    return data.contains(k) ? data.at(k) : v;
  }
  struct Pair {
    K key;
    V value;
  };
  auto values() const { return data | std::views::values; }
  std::vector<Pair> items() const
  {
    std::vector<Pair> result;
    for (const auto &[k, v] : data) {
      result.push_back({k, v});
    }
    return result;
  }
};
struct Chunk {
  void *next = nullptr;
  uint32_t id_session_uid;
  const char *buf;
  size_t size = 16;
  void *prev = nullptr;
  bool is_identical = false, is_identical_future = false;
};
using MemFileChunk = Chunk;
struct Owner;
struct ImplicitSharingInfo;
#ifdef MIXAR_PIN_FIXTURE
struct UndoPin {
  uint64_t address;
  const void *data;
  const Owner *owner;
  size_t bytes;
  bool operator==(const UndoPin &) const = default;
};
#endif
struct Storage {
#ifdef MIXAR_PIN_FIXTURE
  int files = 1;
  bool pooled = true;
  size_t charge = 0;
  Vector<UndoPin> order;
#endif
  struct Entry {
    const void *data;
#ifdef MIXAR_PIN_FIXTURE
    const Owner *sharing_info;
#else
    const ImplicitSharingInfo *sharing_info;
#endif
  };
  Map<uint64_t, Entry> sharing_info_by_address_id;
  Map<uint64_t, size_t> size_by_address_id;
};
struct MemFile {
  struct {
    Chunk *head;
    Chunk *first() const
    {
      return head;
    }
    Chunk *last() const
    {
      auto *p = head;
      while (p && p->next) {
        p = static_cast<Chunk *>(p->next);
      }
      return p;
    }
    struct It {
      Chunk *c;
      Chunk &operator*() const
      {
        return *c;
      }
      bool operator!=(It o) const
      {
        return c != o.c;
      }
      void operator++()
      {
        c = static_cast<Chunk *>(c->next);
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
  } chunks;
  Storage *shared_storage = nullptr;
  size_t size = 0;
  void *pages = nullptr;
};
inline void BLO_undo_release_live(MemFile *file, Vector<MemFileChunk> &headers)
{
  *file = {};
  headers.clear();
}
struct UndoOwnerMap {
  uint32_t owner = 7;
  uint32_t single_scene = 0, shared = 0;
  int shared_by = 0, shared_name = 0, shared_type = 0, orphan_claims = 0;
};
enum { ID_OB, ID_LI, ID_IM, ID_SCE, ID_ME, ID_GR, ID_BR, ID_PA };
enum {
  IDP_GROUP,
  IDP_STRING,
  IDP_IDPARRAY,
  IDP_ARRAY,
  IDP_DOUBLE,
  IDP_FLOAT,
  IDP_BOOLEAN,
  IDP_INT,
  IDP_ID
};
template<typename T> struct Items {
  T *start = nullptr;
  T *finish = nullptr;
  T *first() const
  {
    return start;
  }
  T *begin() const
  {
    return start;
  }
  T *end() const
  {
    return finish;
  }
  bool is_single() const
  {
    return start && start + 1 == finish;
  }
  bool is_empty() const
  {
    return start == finish;
  }
};
struct IDProperty;
struct IDPropertyData {
  void *pointer = nullptr;
  Items<IDProperty> group;
  void *children_map = nullptr;
  int val = 0, val2 = 0;
};
struct IDProperty {
  IDProperty *next = nullptr;
  int flag = 0;
  char name[64] = {};
  struct IDPropertyUIData *ui_data = nullptr;
  IDPropertyData data;
  int len = 0, type = IDP_INT, subtype = 0, totallen = 0;
};
struct ID {
  void *next = nullptr, *prev = nullptr, *newid = nullptr, *orig_id = nullptr, *runtime = nullptr;
  void *asset_data = nullptr, *library_weak_reference = nullptr;
  int tag = 0, us = 0, icon_id = 0;
  uint32_t session_uid;
  bool linked = false;
  struct Library *lib = nullptr;
  int type = ID_OB;
  char name[8] = {};
  unsigned int recalc = 0, recalc_up_to_undo_push = 0;
  unsigned int recalc_after_undo_push = 0;
  short flag = 0;
  IDProperty *properties = nullptr, *system_properties = nullptr;
  void *override_library = nullptr, *py_instance = nullptr;
  ID(uint32_t uid = 0, unsigned int dirty = 0, bool link = false, int t = ID_OB)
      : session_uid(uid), linked(link), type(t), recalc_after_undo_push(dirty)
  {
  }
  int id_type() const
  {
    return type;
  }
};
struct ModifierData {
  int type = 0;
  void *system_properties = nullptr;
  ModifierData *next = nullptr, *prev = nullptr;
  int persistent_uid = 1;
  int flag = 0;
};
struct bConstraint {
  int type = 0;
  float enforce = 0;
};
enum {
  OB_HIDE_VIEWPORT = 2,
  OB_HIDE_RENDER = 4,
  OB_HIDE_CAMERA = 8,
  OB_HIDE_DIFFUSE = 16,
  OB_HIDE_GLOSSY = 32,
  OB_HIDE_TRANSMISSION = 64,
  OB_HIDE_VOLUME_SCATTER = 128,
  OB_HIDE_SHADOW = 256
};
constexpr int OB_MESH = 1, PAROBJECT = 0;
struct Object {
  ID id;
  int type = OB_MESH;
  unsigned visibility = 0, mode = 0;
  int visibility_flag = 0;
  float loc[3] = {}, constinv[4][4] = {};
  float dloc[3]{}, scale[3]{}, dsize[3]{}, dscale[3]{}, rot[3]{}, drot[3]{};
  float quat[4]{}, dquat[4]{}, rotAxis[3]{}, drotAxis[3]{}, rotAngle{}, drotAngle{};
  short flag{}, base_flag{}, rotmode{};
  unsigned short base_local_view_bits{};
  bool pose = false;
  int partype = PAROBJECT;
  Object *parent = nullptr;
  float parentinv[4][4]{};
  ID *data = nullptr;
  struct Material **mat = nullptr;
  char *matbits = nullptr;
  int totcol = 0, actcol = 0;
  struct AnimData *adt = nullptr;
  struct SoftBody *soft = nullptr;
  Items<ModifierData> modifiers;
  Items<bConstraint> constraints;
  void *modifier = nullptr, *runtime = nullptr;
};
#define ID_IS_LINKED(id) ((id)->linked)
#define ELEM(v, a, b, c) ((v) == a || (v) == b || (v) == c)
constexpr short BASE_HIDDEN = 256, BASE_HOLDOUT = 1024, BASE_INDIRECT_ONLY = 2048;
constexpr short BASE_ENABLED_VIEWPORT = 64, BASE_ENABLED_RENDER = 128, BASE_SELECTABLE = 4,
                BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT = 2,
                BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT = 16;
using eViewLayer_Flag = short;
constexpr short OB_SELECT = 1, BASE_SELECTED = 1;
static int lookups = 0;
uint32_t BKE_undo_owner_map_lookup(const UndoOwnerMap *map, uint32_t uid)
{
  ++lookups;
  return uid == 61823 ? 0 : map->owner;
}
inline int BKE_undo_owner_map_size(const UndoOwnerMap *) { return 0; }
constexpr int BKE_UNDOSYS_TYPE_MEMFILE = 1;
struct UndoStep {
  const MemFile *file;
  const UndoOwnerMap *mixar_owners;
  bool use_old_bmain_data = true;
  int type = BKE_UNDOSYS_TYPE_MEMFILE;
  int mixar_serial = 42;
  bool mixar_last_translation = false;
  const char *mixar_declined = nullptr;
  char mixar_detail[192] = {};
  bool skip = false, mixar_mode_barrier = false;
  uint32_t mixar_author_uid = 7;
};
struct UndoStack {
  UndoStep steps[3];
  const UndoStep *mixar_reuse_source = nullptr;
  uint32_t mixar_reuse_tab = 0;
};
using UndoTabsMemfileGetFn = const MemFile *(*)(const UndoStep *);
}  // namespace blender

#include "undo_tabs_reuse.hh"
namespace blender::undo_tabs {
inline std::unordered_map<std::string, std::vector<int>> test_offsets;
inline const auto &pointer_offsets(const char *name)
{
  return test_offsets[name];
}
}  // namespace blender::undo_tabs
#include "undo_tabs_translation.hh"
