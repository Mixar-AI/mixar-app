/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <array>
#include <unordered_set>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <functional>
#include <ranges>
#include <mutex>
#include "graph_patch_visibility.hh"
#include <span>
#include <utility>
#include <unordered_map>

#include "sparse_plan.hh"
#include "sparse_work.hh"
#include "sparse_binding.hh"

using uint = unsigned int;

namespace blender {
template<typename T> struct Set : std::unordered_set<T> {
  void add(T value) { this->insert(value); }
};
namespace threading {
template<typename T> struct EnumerableThreadSpecific : std::array<T, 2> {
  T &local() { return this->front(); }
};
}  // namespace threading
struct ID {
  int name = 3, recalc = 0;
  struct bNodeTree *tree = nullptr;
  int tag = 0;
};
struct bNodeTree {
  ID id;
};
struct Depsgraph {};
namespace deg {

template<typename T, int N = 0> struct Vector : std::vector<T> {
  void append(T value)
  {
    this->push_back(value);
  }
  T *first() { return this->empty() ? nullptr : this->data(); }
  bool is_empty() const
  {
    return this->empty();
  }
  int64_t size() const
  {
    return std::vector<T>::size();
  }
  std::span<T const> as_span() const
  {
    return *this;
  }
  auto index_range() const { return std::views::iota(int64_t(0), size()); }
  const auto &values() const
  {
    return *this;
  }
};
template<class T> using Span = std::span<T const>;
template<class T> using FunctionRef = std::function<T>;
template<class T> T *MEM_new(const char *)
{
  return new T;
}
template<class T> void MEM_delete(T *p)
{
  delete p;
}
template<class T, class... Args> bool elem(T x, Args... args)
{
  return ((x == args) || ...);
}

#define ELEM elem
#define BLI_assert assert
#define BLI_assert_msg(cond, message) assert(cond)
#define DEG_DEBUG_PRINTF(...)
#define GS(name) (name)
#define DEG_graph_id_type_tag(graph, name) ((void)0)
#define BLI_time_now_seconds() 0.0

enum class NodeType {
  OPERATION,
  LAYER_COLLECTIONS, SHADING,
  VISIBILITY,
  SYNCHRONIZATION,
  COPY_ON_EVAL,
  GEOMETRY,
  PARTICLE_SYSTEM,
  PARTICLE_SETTINGS,
  EVAL_POSE,
  BONE
};
enum class OperationCode {
  NORMAL, MODIFIER, HIERARCHY, LIGHT_LINKING_UPDATE, SHADING, SHADING_DONE,
  OBJECT_FROM_LAYER_ENTRY,
  OBJECT_FROM_LAYER_EXIT,
  VIEW_LAYER_EVAL,
  OBJECT_BASE_FLAGS,
  VISIBILITY,
  SYNCHRONIZE_TO_ORIGINAL
};
enum OperationFlag {
  DEPSOP_FLAG_NEEDS_UPDATE = 1,
  DEPSOP_FLAG_DIRECTLY_MODIFIED = 2,
  DEPSOP_FLAG_USER_MODIFIED = 4,
  DEPSOP_FLAG_AFFECTS_VISIBILITY = 16,
  DEPSOP_FLAG_MUTE = 32,
  DEPSOP_FLAG_FLUSH = 4,
  DEPSOP_FLAG_CLEAR_ON_EVAL = 7,
};
enum {
  RELATION_NO_VISIBILITY_CHANGE = 8,
  RELATION_FLAG_CYCLIC = 1,
  RELATION_FLAG_NO_FLUSH = 2,
  RELATION_FLAG_FLUSH_USER_EDIT_ONLY = 4,
  ID_OB = 3,
  OB_MBALL,
  eModifierType_Fluid,
  eModifierType_DynamicPaint,
  MOD_FLUID_TYPE_DOMAIN,
  MOD_DYNAMICPAINT_TYPE_CANVAS
};
struct ModifierData {
  int type;
  int mode = 0, name = 0;
};
struct FluidModifierData : ModifierData {
  int type;
};
struct DynamicPaintModifierData : ModifierData {
  int type;
};
struct Object : ID {
  ID &id = *this;
  bool light_linking = false;
  struct Runtime {
    int local_collections_bits = 0;
  } data, *runtime = &data;
  int flag = 0, visibility_flag = 0, base_flag = 0, base_local_view_bits = 0, mode = 0;
  int type = 0;
  mutable Vector<ModifierData> modifiers;
};
struct OperationNode;
struct ComponentNode;
struct IDNode {
  int id_type = ID_OB;
  bool has_base = true;
  Base *mixar_base = nullptr;
  Relation *mixar_edge = nullptr;
  Object object;
  ID *id_orig = &object, *id_cow = &object;
  Vector<ComponentNode *> components;
  bool is_enabled_on_eval = true, is_visible_on_build = true, is_cow_explicitly_tagged = false;
  int id_cow_recalc_backup = 0;
  int64_t mixar_order = 0;
  int custom_flags = 0;
  bool is_user_modified = false, mixar_recalc = false, mixar_modified = false;
  ComponentNode *find_component(NodeType);
};
struct ComponentNode {
  NodeType type = NodeType::GEOMETRY;
  Vector<OperationNode *> operations;
  IDNode *owner = nullptr;
  bool possibly_affects_visible_id = true;
  bool affects_visible_id = true, is_user_modified = false;
  int custom_flags = 0;
  OperationNode *find_operation(OperationCode, int = 0) const
  {
    return operations.front();
  }
  OperationNode *get_entry_operation()
  {
    return operations.front();
  }
};
ComponentNode *IDNode::find_component(NodeType type)
{
  for (auto *c : components) {
    if (c->type == type)
      return c;
  }
  return nullptr;
}
struct Relation {
  OperationNode *from, *to;
  int flag;
};
struct OperationNode {
  NodeType type = NodeType::OPERATION;
  ComponentNode *owner = nullptr;
  Vector<Relation *> inlinks, outlinks;
  std::function<void(blender::Depsgraph *)> evaluate;
  bool is_noop() const
  {
    return !evaluate;
  }
  OperationCode opcode = OperationCode::NORMAL;
  int flag = 0;
  bool scheduled = false, mixar_listed = false, mixar_parked = false;
  int custom_flags = 0;
  uint32_t num_links_pending = 0;
  struct {
    void reset_current() {}
    double current_time = 0;
  } stats;
};
struct Depsgraph;
struct TimeSourceNode {
  bool tagged_for_update = false;
  sparse::Layer layer;
  sparse::Work<OperationNode, IDNode> work;
  void flush_update_tag(Depsgraph *) {}
};
}  // namespace deg

struct Base {
  deg::Object *object = nullptr;
  Base *base_orig = nullptr, *next = nullptr;
  int flag = 0, flag_from_collection = 0, flag_legacy = 0, local_view_bits = 0;
  int local_collections_bits = 0;
};
struct ViewLayerRuntime {
  struct {
    std::atomic<uint64_t> generation = 0;
  } object_bases_array_mutex;
};
struct Collection {
  ID id;
};
struct LayerCollection {
  LayerCollection *next = nullptr;
  Collection *collection = nullptr;
  int flag = 0, runtime_flag = 0, local_collections_bits = 0;
  struct List {
    LayerCollection *head = nullptr;
    LayerCollection *first() const { return head; }
  } layer_collections;
};
struct ViewLayer {
  LayerCollection *active_collection = nullptr;
  LayerCollection::List layer_collections;
  deg::Vector<Base> object_bases;
  ViewLayerRuntime *runtime = nullptr;
  Base *basact = nullptr;
  int flag = 0, name = 0;
};
namespace deg {
struct Scene {
  struct {
    int cfra = 1;
    float subframe = 0;
  } r;
  int property = 0, customdata_mask = 0, customdata_mask_modal = 0;
  Collection *master_collection = nullptr;
  ID id;
  bool set = false, adt = false;
  struct {
    ViewLayer layer;
    bool single = true;
    bool is_single() const { return single; }
    ViewLayer *first() { return &layer; }
  } view_layers;
};
enum {
  ID_RECALC_SELECT = 1,
  ID_RECALC_BASE_FLAGS = 2,
  ID_RECALC_SYNC_TO_EVAL = 4,
  ID_RECALC_PARAMETERS = 8,
  ID_RECALC_HIERARCHY = 16,
  ID_RECALC_EDITORS = 32, ID_RECALC_TAG_FOR_UNDO = 64,
  DAG_EVAL_VIEWPORT = 0,
  OB_MODE_OBJECT = 0,
  OB_MODE_PARTICLE_EDIT = 12
};
#define STREQ(a,b) ((a)==(b))
inline bool BKE_animdata_id_is_animated(const ID *) { return true; }
inline bool BKE_view_layer_is_synced(const ViewLayer &v) { return v.flag == 0; }
using Main = int;
#include "sparse_visibility_test.hh"
struct Depsgraph {
  struct {
    bool active = false;
    bool empty() const { return !active; }
  } light_linking_cache;
  bool patch_visibility_cycle = false;
  std::mutex patch_visibility_mutex;
  std::unique_ptr<patch::Snapshot> patch_snapshot;
  Vector<OperationNode *> operations, entry_tags;
  Vector<IDNode *> id_nodes;
  TimeSourceNode time;
  TimeSourceNode *time_source = &time;
  bool use_visibility_optimization = false, is_evaluating = false;
  bool document_updated = false, document_updated_backup = false;
  char id_type_updated[4]{}, id_type_updated_backup[4]{};
  bool need_update_nodes_visibility = false, is_active = true;
  Main *bmain = nullptr;
  Scene *scene = nullptr, *scene_cow = nullptr;
  ViewLayer *view_layer = nullptr;
  bool is_render_pipeline_depsgraph = false, has_animated_visibility = false;
  int mode = DAG_EVAL_VIEWPORT;
  std::unordered_map<const ID *, IDNode *> lookup;
  ID *get_cow_id(ID *id) { return lookup.at(id)->id_cow; }
  IDNode *find_id_node(const ID *id) { return lookup.at(id); }
};
struct DEGEditorUpdateContext {
  Main *bmain;
  blender::Depsgraph *depsgraph;
  Scene *scene;
  ViewLayer *view_layer;
};
struct DepsNodeFactory {
  int id_recalc_tag() const
  {
    return 1;
  }
};
DepsNodeFactory *type_get_factory(NodeType)
{
  static DepsNodeFactory f;
  return &f;
}
bool deg_eval_copy_is_expanded(ID *)
{
  return true;
}
void deg_editors_id_update(const DEGEditorUpdateContext *, ID *) {}
struct TaskParallelTLS {};
struct TaskParallelSettings {
  int min_iter_per_thread;
};
void BLI_parallel_range_settings_defaults(TaskParallelSettings *) {}
template<class F>
void BLI_task_parallel_range(int a, int b, void *data, F fn, TaskParallelSettings *)
{
  for (; a < b; a++)
    fn(data, a, nullptr);
}
struct TaskPool {
  void *user;
  std::deque<std::function<void()>> tasks{};
  int pushed = 0;
  bool cancel = false;
};
using Task = void (*)(TaskPool *, void *);
void *BLI_task_pool_user_data(TaskPool *pool)
{
  return pool->user;
}
void BLI_task_pool_push(TaskPool *pool, Task run, void *p, bool owned, Task free_task)
{
  ++pool->pushed;
  pool->tasks.emplace_back([=]() {
    if (!pool->cancel)
      run(pool, p);
    if (owned)
      free_task(pool, p);
  });
}
void BLI_task_pool_work_and_wait(TaskPool *pool)
{
  while (!pool->tasks.empty()) {
    pool->tasks.front()();
    pool->tasks.pop_front();
  }
}
uint32_t atomic_sub_and_fetch_uint32(uint32_t *p, int n)
{
  auto old = std::atomic_ref<uint32_t>(*p).fetch_sub(n);
  assert(old);
  return old - n;
}
bool atomic_fetch_and_or_uint8(uint8_t *p, uint8_t n)
{
  return std::atomic_ref<bool>(*reinterpret_cast<bool *>(p)).exchange(n != 0);
}
using GSQueue = std::deque<OperationNode *>;
GSQueue *BLI_gsqueue_new(size_t)
{
  return new GSQueue;
}
void BLI_gsqueue_free(GSQueue *q)
{
  delete q;
}
bool BLI_gsqueue_is_empty(GSQueue *q)
{
  return q->empty();
}
void BLI_gsqueue_push(GSQueue *q, OperationNode **p)
{
  q->push_back(*p);
}
void BLI_gsqueue_pop(GSQueue *q, OperationNode **p)
{
  *p = q->front();
  q->pop_front();
}

template<class T> struct Stack : Vector<T> {
  void push(T p)
  {
    this->append(p);
  }
  T pop()
  {
    auto *v = this->back();
    this->pop_back();
    return v;
  }
};
int graph_count = 1;
auto get_all_registered_graphs(Main *)
{
  return std::views::iota(0, graph_count);
}
void deg_graph_flush_updates(Depsgraph *);
#include "sparse_copy_stubs.hh"
enum eUpdateSource { DEG_UPDATE_SOURCE_USER_EDIT, DEG_UPDATE_SOURCE_RELATIONS };
}  // namespace deg
using deg::Span;
using deg::ID_RECALC_SELECT;
using deg::ID_RECALC_SYNC_TO_EVAL;
}  // namespace blender
#include "selection.inc"
namespace blender {
#include "depsgraph_base_tags.inc"
}  // namespace blender
#include "sparse_edges.hh"
#include "layer.inc"
namespace blender {
enum { INDEX_ID_MAX = 4, ID_RECALC_ALL = 255, ID_RECALC_NTREE_OUTPUT = 2, ID_NT = 1,
       ID_TAG_RUNTIME = 16 };
namespace deg {
#include "evaluation.inc"

}  // namespace deg
using deg::Span;
namespace bke {
bNodeTree *node_tree_from_id(ID *p)
{
  return p->tree;
}
}  // namespace bke
auto IndexRange(int n)
{
  return std::views::iota(0, n);
}
bool DEG_id_type_any_updated(Depsgraph *)
{
  return true;
}
bool DEG_id_type_updated(Depsgraph *g, int i)
{
  return reinterpret_cast<deg::Depsgraph *>(g)->id_type_updated[i] != 0;
}
struct DEGIDIterData {
  Depsgraph *graph;
  bool only_updated;
  size_t id_node_index, num_id_nodes;
};
struct BLI_Iterator {
  void *data = nullptr;
  bool valid = true, skip = false;
  ID *current = nullptr;
};
void DEG_iterator_ids_next(BLI_Iterator *);
#include "depsgraph_query_ids.inc"
#include "recalc.inc"
}  // namespace blender
