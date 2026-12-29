/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Exercise the production batch's plan, staging and publication with
 * instrumented native reader boundaries. No Blender runtime required. */
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <functional>
#include <optional>
#include <span>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace blender {
using uint = unsigned;
template<class T> using FunctionRef = std::function<T>;
template<class T> using Span = std::span<const T>;
template<class T> struct Vector : std::vector<T> {
  void append(T v)
  {
    this->push_back(v);
  }
  bool is_empty() const
  {
    return this->empty();
  }
};
template<class K, class V> struct Map : std::unordered_map<K, V> {
  bool add(K k, V v)
  {
    return this->emplace(k, v).second;
  }
};
template<class T> struct Set : std::unordered_set<T> {
  void add(T v)
  {
    this->insert(v);
  }
};
template<class A, class... B> bool ELEM(A a, B... b)
{
  return ((a == b) || ...);
}
#define ID_IS_LINKED(id) (id)->lib
#define BLI_assert assert
#define ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) ((id)->flag & 8)
#define STRNCPY strcpy
#define STREQ(a, b) (!strcmp(a, b))
#define UNUSED_VARS_NDEBUG(a) ((void)(a))
enum {
  ID_SCE,
  ID_GR,
  ID_ME,
  ID_OB,
  ID_MA,
  ID_IM,
  ID_SCR,
  ID_SCRN,
  ID_WS,
  ID_WM,
  ID_BR, ID_LI, ID_LINK_PLACEHOLDER,
  IDTYPE_FLAGS_NO_MEMFILE_UNDO,
  OB_MESH,
  OB_EMPTY,
  ID_TAG_LOCAL,
  ID_TAG_NEW,
  MAIN_IDMAP_TYPE_UID,
  MAX_ID_NAME = 64,
  OB_MODE_OBJECT = 0,
  ID_RECALC_SOURCE = 128, ID_RECALC_SELECT = 256, ID_RECALC_SYNC_TO_EVAL = 512,
  ID_FLAG_LINKED_AND_PACKED = 1,
  IDWALK_RET_NOP,
  IDWALK_RET_STOP_ITER,
  IDWALK_READONLY,
  IDWALK_INCLUDE_UI
};
struct ID {
  int type_code = ID_ME;
  uint session_uid = 0;
  bool lib = false, asset_data = false;
  struct Override { ID *reference, *hierarchy_root; } *override_library = nullptr;
  unsigned recalc = 0, recalc_after_undo_push = 0, recalc_up_to_undo_push = 0;
  int flag = 0, tag = 0;
  char name[64] = "MEtest";
  int id_type() const
  {
    return type_code;
  }
};
struct Key {};
struct Mesh {
  ID id;
  Key *key = nullptr;
};
struct Object {
  ID id;
  int type = OB_MESH, mode = OB_MODE_OBJECT;
  short flag = 0, base_flag = 0;
};
struct bNodeTree {
  ID id;
};
namespace bke {
bNodeTree *node_tree_from_id(ID *)
{
  return nullptr;
}
}  // namespace bke
struct Layer {
  char name[12] = "Layer";
};
template<class T> struct One {
  T data;
  bool is_single() const
  {
    return true;
  }
  T *first()
  {
    return &data;
  }
  const T *first() const
  {
    return &data;
  }
};
struct Scene {
  ID id;
  One<Layer> view_layers;
  bool set = false, master_collection = true;
};
struct IDTypeInfo {
  int id_code, flags;
  size_t struct_size;
  bool foreach_cache = false;
};
IDTypeInfo *BKE_idtype_get_info_from_id(const ID *id)
{
  static IDTypeInfo type;
  const bool ui = ELEM(id->id_type(), ID_SCR, ID_WS, ID_WM, ID_BR);
  type = {id->id_type(), ui ? IDTYPE_FLAGS_NO_MEMFILE_UNDO : 0, ui ? sizeof(ID) :
              id->id_type() == ID_OB ? sizeof(Object) : sizeof(Mesh)};
  return &type;
}
template<class T> T id_cast(ID *id)
{
  return reinterpret_cast<T>(id);
}
struct MemFileChunk {
  uint id_session_uid;
  const char *buf;
  size_t size;
};
struct MemFile;
void BLO_memfile_expand(MemFile *) {}
struct MemFile {
  Vector<MemFileChunk> chunks;
};
template<class T> using ListBaseT = std::vector<T *>;
struct Collection {
  ID id;
  int flag = 0;
};
constexpr int ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE = 512;
constexpr int COLLECTION_HAS_OBJECT_CACHE = 16, COLLECTION_HAS_OBJECT_CACHE_INSTANCED = 64;
constexpr int LIB_ID_CREATE_NO_DEG_TAG = 256;
constexpr int ID_RECALC_GEOMETRY = 4;
struct Main {
  Vector<Object> objects;
  Vector<Collection> collections;
  One<Scene> scenes;
  Vector<ID *> libraries;
  bool no_resync = false, relations = false, id_map = false, split_mains = false;
  bool is_read_invalid = false, need_preview_render_restart = false;
  ListBaseT<ID> list;
};
namespace bke {
void node_tree_update_all_new(Main &) {}
}  // namespace bke
Vector<ID *> ids, dense_ids;
Span<ID *> BKE_undo_tabs_batch_ids(Span<ID *> &dense, Scene *&)
{
  dense = dense_ids;
  return ids;
}
uint protected_uid;
bool BKE_undo_tabs_mode_dependency(const ID &id) { return id.session_uid == protected_uid; }
bool BKE_undo_tabs_batch_absent(uint uid)
{
  return uid == 3 || uid == 60001;
}
int cancelled;
void BKE_undo_tabs_batch_cancel() { ++cancelled; }
void BKE_undo_tabs_batch_restored(ID &) {}
struct UndoRunReader {
  auto probe_header(int type);
  ID *const *batch_ids = nullptr;
  size_t batch_size = 0;
  ID *batch_lookup(uint uid) const { return uid < batch_size ? batch_ids[uid] : nullptr; }
  const MemFileChunk *chunk = nullptr;
  size_t pos = 0;
  struct {
    int reader;
  } undo;
  static UndoRunReader *get(UndoRunReader *c)
  {
    return c;
  }
};
struct BHead {
  const void *old;
  int nr;
  int64_t len;
  int code;
};
struct BHeadN {
  BHead bhead;
};
std::optional<BHead> BLO_readfile_read_bhead(int *reader, int)
{
  const auto *c = reinterpret_cast<UndoRunReader *>(reinterpret_cast<char *>(reader) -
                                                    offsetof(UndoRunReader, undo));
  const auto *id = reinterpret_cast<const ID *>(c->chunk->buf);
  return BHead{id, 1, int64_t(c->chunk->size), id->lib && !id->flag ? ID_LINK_PLACEHOLDER :
                                                       id->id_type() == ID_SCR ? ID_SCRN : id->id_type()};
}
auto UndoRunReader::probe_header(int type)
{
  return BLO_readfile_read_bhead(&undo.reader, type);
}
using Index = Map<uint32_t, ID *>;
struct FileData {
  struct {
    Index map;
  } lib_storage;
  decltype(lib_storage) *libmap = &lib_storage;
  Main *bmain, *old_bmain, *fd_bmain;
  UndoRunReader *file;
  Index *new_idmap_uid;
  struct {
    int bhead_type()
    {
      return 0;
    }
  } blender_header;
  int cache_storage;
};
struct BlendFileReadParams {
  int undo_direction;
};
struct BlendFileReadReport {};
struct UndoProfile {
  static bool enabled() { return false; }
  void mark(const char *) {}
};
FileData *blo_filedata_from_memfile(MemFile *, BlendFileReadParams *, BlendFileReadReport *)
{
  static FileData fd{};
  static UndoRunReader reader;
  fd.file = &reader;
  return &fd;
}
void blo_filedata_free(FileData *fd)
{
  delete fd->new_idmap_uid;
}
Index *BKE_main_idmap_create(Main *, bool, void *, int)
{
  return new Index;
}
int uid_inserts = 0;
void BKE_main_idmap_insert_id(Index *m, ID *id)
{
  ++uid_inserts;
  assert(m->add(id->session_uid, id));
}
void BKE_main_idmap_remove_id(Index *m, ID *id)
{
  assert(m->erase(id->session_uid));
}
ID *BKE_main_idmap_lookup_uid(Index *m, uint uid)
{
  return m->contains(uid) ? m->at(uid) : nullptr;
}
Main *BKE_main_new()
{
  return new Main;
}
void BKE_main_free(Main *m) { delete m; }
void BKE_main_init_from_reference(Main &, Main &) {}
void blo_split_main(Main *m) { m->split_mains = true; }
void blo_join_main(Main *m) { m->split_mains = false; }
void BKE_layer_collection_resync_forbid(Main &m) { m.no_resync = true; }
void BKE_layer_collection_resync_allow(Main &m) { m.no_resync = false; }
enum class UndoPartialDecision { Restore };
UndoPartialDecision BKE_undo_tabs_partial_decide(uint, bool)
{
  return UndoPartialDecision::Restore;
}
int direct_link_id_restore_recalc(FileData *, ID *stored, ID *, bool)
{
  return stored->lib ? 8 : 0;
}
int reads, setups, records, edited, invalid, swaps;
struct UndoTreeRecalc {
  ID *live = nullptr;
  unsigned int recalc = 0, up_to = 0;
};
int undo_tree_recalc(FileData *, const UndoTreeRecalc &tree)
{
  return tree.recalc;
}
Object selected;
bool BKE_undo_tabs_partial_try_reuse(ID &id, ID &, bool &metadata, UndoTreeRecalc *,
                                     const char *refusal, const char **selection)
{
  if (id.id_type() == ID_OB) {
    metadata = true;
    *selection = reinterpret_cast<const char *>(&selected);
  }
  return !refusal && id.session_uid != uint(edited);
}
bool collision;
int registered_names, removed_names;
bool BKE_main_namemap_contain_name(Main &, void *, int, const char *name)
{
  return collision && STREQ(name, "renamed");
}
bool BKE_main_namemap_get_unique_name(Main &, ID &, char *)
{
  ++registered_names;
  return false;
}
void BKE_main_namemap_remove_id(Main &, ID &)
{
  ++removed_names;
}
void *newlibadr(FileData *, ID *, bool, void *key) { return key; }
int ui_maps, link_maps;
void oldnewmap_lib_insert(FileData *, const void *key, ID *id, int code)
{
  if (id->lib || id->id_type() == ID_LI) {
    assert(key == id && code == id->id_type());
    ++link_maps;
  }
  if (ELEM(code, ID_SCR, ID_SCRN, ID_WS, ID_WM, ID_BR)) {
    assert(key != id && code == id->id_type() && code != ID_SCRN);
    assert(static_cast<const ID *>(key)->session_uid == id->session_uid);
    ++ui_maps;
  }
}
struct LibraryIDLinkCallbackData {
  ID **id_pointer;
};
ID *ui_link = nullptr, *link_owner = nullptr;
void BKE_library_foreach_ID_link(Main *, ID *owner, auto fn, void *, int)
{
  if (owner != link_owner) return;
  LibraryIDLinkCallbackData link{&ui_link};
  fn(&link);
}
BHeadN *get_bhead(FileData *fd)
{
  static BHeadN head;
  head.bhead = *BLO_readfile_read_bhead(&fd->file->undo.reader, 0);
  return &head;
}
bool read_libblock(
    FileData *fd, Main *stage, BHead *head, int, int, bool, ID **out, ID *const *old)
{
  assert(setups == 0 && swaps == 0 && stage->split_mains && stage->no_resync);
  if (++reads == invalid) {
    return false;
  }
  *out = (ID *)head->old;
  stage->list.push_back(*out);
  BKE_main_idmap_insert_id(fd->new_idmap_uid, *old ? *old : *out);
  return true;
}
void BKE_undo_tabs_partial_record(ID &)
{
  ++records;
}
auto *which_libbase(Main *m, int)
{
  return &m->list;
}
void BLI_remlink(auto *list, ID *id)
{
  const auto it = std::find(list->begin(), list->end(), id);
  assert(it != list->end());
  list->erase(it);
}
void BLI_addtail(auto *list, ID *id)
{
  list->push_back(id);
}
void id_sort_by_name(auto *, ID *, ID *) {}
void read_libblock_undo_restore_at_old_address(FileData *fd, Main *in, ID *id, ID *old)
{
  assert(setups == 1 && id != old);
  ++swaps;
  std::swap(*id, *old);
  BLI_remlink(&in->list, id);
  BLI_remlink(&fd->old_bmain->list, old);
  BLI_addtail(&in->list, old);
  BLI_addtail(&fd->old_bmain->list, id);
}
#include "undo_swap_stubs.hh"
void lib_link_all(FileData *, Main *) {}
void BLO_readfile_id_runtime_data_free_all(Main &) {}
void blo_cache_storage_init(FileData *, Main *) {}
void blo_cache_storage_old_bmain_clear(FileData *, Main *) {}
void BKE_idtype_id_foreach_cache(ID *, int, int) {}
int blo_cache_storage_entry_restore_in_new;
namespace animrig {
struct Slot {
  static void users_invalidate(Main &) {}
};
}  // namespace animrig
void BKE_main_collections_parent_relations_rebuild(Main *) {}
int invalidated, tagged;
void BKE_collection_object_cache_free(Main *, Collection *collection, int flags)
{
  ++invalidated;
  tagged += !(flags & LIB_ID_CREATE_NO_DEG_TAG);
  collection->flag = 0;
}
void BKE_collections_after_lib_link(Main *) {}
void BKE_scene_set_background(Main *, Scene *) {}
void BKE_undo_tabs_restore_users(Main *, bool batch) { assert(batch); }
#include "intern/readfile_undo_batch.hh"
}  // namespace blender
using namespace blender;
int main() {
  constexpr int n = 60000;
  Main main;
  main.collections.resize(243);
  main.collections[17].flag = COLLECTION_HAS_OBJECT_CACHE_INSTANCED;
  MemFile file;
  /* First run is Animation, file code SN, ID name SR. Include a new
   * bubble screen, a closed screen and all other live-only types. */
  ID ui[] = {{ID_SCR, n + 2}, {ID_SCR, n + 3}, {ID_WS, n + 4}, {ID_WM, n + 5}, {ID_BR, n + 6}};
  ID live[] = {{ID_SCR, n + 2}, {ID_SCR, n + 1}, {ID_WS, n + 4}, {ID_WM, n + 5}, {ID_BR, n + 6}};
  for (auto &id : ui)
    file.chunks.append({id.session_uid, reinterpret_cast<const char *>(&id), sizeof(ID)});
  for (auto &id : live)
    ids.append(&id);
  dense_ids.resize(n * 2);
  Object unselected;
  selected.id = unselected.id = {ID_OB, n + 7};
  selected.flag = selected.base_flag = 1;
  dense_ids[n + 7] = &unselected.id;
  file.chunks.append({n + 7, reinterpret_cast<const char *>(&selected), sizeof(Object)});
  std::vector<Mesh> old(n), target(n);
  for (int i = 0; i < n; ++i) {
    old[i].id.session_uid = target[i].id.session_uid = i + 1;
    if (i != 1) { /* resurrect one */
      if (i == 2) { ids.append(&old[i].id); }
      else { dense_ids[i + 1] = &old[i].id; }
      main.list.push_back(&old[i].id);
    }
    if (i != 2) { /* retire one */
      file.chunks.append({uint(i + 1), reinterpret_cast<const char *>(&target[i]), sizeof(Mesh)});
    }
  }
#include "undo_batch_library.hh"
  collision = true;
  assert(!attempt() && !reads && !registered_names && !removed_names);
  collision = false;
  for (int stop : {1, 2}) {
    invalid = stop;
    reads = 0;
    assert(!attempt() && reads == stop && !setups && !records && !swaps && main.list == initial);
    assert(!registered_names && !removed_names && !invalidated && !tagged);
  }
  assert(cancelled == 8 && !unselected.flag && !unselected.base_flag && !unselected.id.recalc);
  invalid = reads = 0;
  link_maps = ui_maps = uid_inserts = 0;
  assert(attempt());
  assert(unselected.flag && unselected.base_flag && (unselected.id.recalc & ID_RECALC_SELECT));
  assert(uid_inserts == 10 && archive.id.recalc_up_to_undo_push == 9);
  assert(ui_maps == 4 && link_maps == 3 && archive.id.recalc == 8 && linked.recalc == 0);
  assert(registered_names == 2 && removed_names == 2);
  assert(STREQ(old[edited - 1].id.name, "MErenamed"));
  assert(invalidated == 1 && tagged == 0);
  main.collections[9].id.tag = ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE;
  undo_batch::invalidate_collections(main);
  assert(invalidated == 2 && tagged == 1);
  assert(reads == 2 && swaps == 1 && setups == 1 && records == 3);
  assert(main.list.size() == n - 1);
  assert(main.list.back() == &old[edited - 1].id);
  assert(main.list[n - 2] != &old[2].id);
  assert(main.list[n - 3] == &target[1].id);
}
