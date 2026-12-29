/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited */
/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <atomic>
#include <cassert>
#include <vector>

using uint = unsigned int;
#define MEM_SAFE_DELETE(x) x = nullptr
#define BLI_assert assert
enum {
  COLLECTION_HAS_OBJECT_CACHE = 1,
  COLLECTION_HAS_OBJECT_CACHE_INSTANCED = 2,
  ID_RECALC_GEOMETRY = 4,
  ID_RECALC_HIERARCHY = 8,
  LIB_ID_CREATE_NO_MAIN = 16,
  LIB_ID_CREATE_NO_DEG_TAG = 32,
  VIEW_LAYER_OUT_OF_SYNC = 64,
};
struct ID {
  void *next = nullptr;
  bool tagged = false;
};
struct Collection;
struct CollectionParent {
  Collection *collection;
};
struct List {
  int frees = 0;
  void free_no_destruct() { frees++; }
};
struct Runtime {
  bool inspection_frozen = false;
  List object_cache, object_cache_instanced;
  void *object_index = nullptr, *object_index_instanced = nullptr;
  std::atomic<bool> cache_ready{true}, instanced_cache_ready{true};
  std::vector<CollectionParent> parents;
};
struct ViewLayer {
  Runtime *runtime;
  int flag = 0;
};
struct Collection {
  Runtime *runtime;
  ID id;
  int flag = 3;
};
struct Scene {
  Collection *master_collection;
  mutable std::vector<ViewLayer> view_layers;
  ID id;
};
template<class T> struct Head {
  T *item;
  T *first() const { return item; }
};
struct Main {
  Head<Scene> scenes;
  Head<Collection> collections;
  int no_resync = 0;
};
void DEG_id_tag_update_ex(Main *, ID *id, uint) { id->tagged = true; }
bool BKE_layer_collection_local_sync_all(const Main *) { return true; }

#include "inspection.inc"

int main()
{
  Runtime private_master, private_layer, normal_master, normal_layer, shared;
  Collection copy{&private_master}, source{&normal_master}, child{&shared};
  Scene a{&source, {{&normal_layer}}}, b{&copy, {{&private_layer}}};
  a.id.next = &b;
  Main main_db{{&a}, {&child}};
  shared.parents = {{&source}, {&copy}};
  assert(BKE_main_collection_sync(&main_db));
  assert(b.view_layers[0].flag == VIEW_LAYER_OUT_OF_SYNC);
  b.view_layers[0].flag = 0;
  private_master.inspection_frozen = private_layer.inspection_frozen = true;
  for (int i = 0; i < 10; i++) {
    a.view_layers[0].flag = 0;
    assert(BKE_main_collection_sync(&main_db));
    assert(a.view_layers[0].flag == VIEW_LAYER_OUT_OF_SYNC && !b.view_layers[0].flag);
    BKE_collection_object_cache_free(&main_db, &child, 0);
    BKE_main_collections_object_cache_free(&main_db);
    assert(private_master.cache_ready && private_master.instanced_cache_ready);
    assert(!copy.id.tagged && source.id.tagged && child.id.tagged);
    assert(normal_master.object_cache.frees == (i + 1) * 2);
  }
  collection_object_cache_free(nullptr, &copy, LIB_ID_CREATE_NO_DEG_TAG, 0);
  assert(private_master.object_cache.frees == 1 && private_master.object_cache_instanced.frees == 1);
}
