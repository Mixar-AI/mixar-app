/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cassert>
#include <cstdint>
#include <cstring>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <ranges>
#include <set>
#include <vector>

#define BLI_assert assert
#define STREQ(a, b) (std::strcmp(a, b) == 0)

namespace blender {
template<class T, int = 0> struct Vector : std::vector<T> {
  using std::vector<T>::vector;
  void append(T item) { this->push_back(std::move(item)); }
  template<class... A> void append_as(A... a) { this->emplace_back(a...); }
  int64_t size() const { return std::vector<T>::size(); }
  auto index_range() const { return std::views::iota(0, int(size())); }
  T &first() { return this->front(); }
  T &last() { return this->back(); }
  T pop_last() { T value = last(); this->pop_back(); return value; }
  bool is_empty() const { return this->empty(); }
  const std::vector<T> &as_span() const { return *this; }
};

template<class T> struct Set : std::set<T> {
  bool add(T item) { return this->insert(item).second; }
  void remove(T item) { this->erase(item); }
  void clear_and_keep_capacity() { this->clear(); }
};

template<class K, class V> struct Map : std::map<K, V> {
  V &lookup_or_add_default(K key) { return (*this)[key]; }
  V &lookup_or_add(K key, V value) { return this->try_emplace(key, value).first->second; }
  V &lookup(K key) { return this->at(key); }
  V *lookup_ptr(K key) { return this->contains(key) ? &this->at(key) : nullptr; }
  V lookup_default(K key, V fallback) const { return this->contains(key) ? this->at(key) : fallback; }
  struct Entry { K key; V &value; };
  auto items()
  {
    return std::views::transform(*this, [](auto &pair) { return Entry{pair.first, pair.second}; });
  }
  auto keys() { return std::views::keys(*this); }
  auto values() { return std::views::values(*this); }
  void remove(K key) { this->erase(key); }
  bool is_empty() const { return this->empty(); }
  void clear_and_keep_capacity() { this->clear(); }
};

template<class T> using Span = std::vector<T>;
inline double BLI_time_now_seconds() { return 0; }
enum { ID_OB, ID_MA, ID_GR, ID_ME, ID_LA, ID_CA, ID_SCE, ID_NT, ID_IM, RELATION_CHECK_BEFORE_ADD };
struct IDProperty {
  struct { void *pointer; } data;
};
constexpr int IDP_TYPE_FILTER_ID = 0;
template<class F> void IDP_foreach_property(IDProperty *prop, int, F visit) { visit(prop); }
template<class T> T id_cast(auto *id) { return reinterpret_cast<T>(id); }
struct ID {
  int type;
  const char *name = "ID";
  IDProperty *properties = nullptr, *system_properties = nullptr;
  bool lib = false, override_library = false;
  uint32_t session_uid = 0;
  int id_type() const { return type; }
};
constexpr int NTREE_SHADER = 1;
struct bNode {
  ID *id;
  bool is_group() const { return id && id->type == ID_NT; }
};
struct bNodeTree {
  ID id{ID_NT};
  int type = NTREE_SHADER;
  Vector<bNode *> nodes;
  const auto &all_nodes() const { return nodes; }
};
struct Collection;
struct Object {
  ID id{ID_OB};
  Object *parent = nullptr;
  ID *data = nullptr;
  Collection *instance_collection = nullptr;
};
struct CollectionObject { Object *ob; };
struct CollectionChild { Collection *collection; };
struct Collection {
  ID id{ID_GR};
  Vector<CollectionObject> gobject;
  Vector<CollectionChild> children;
};
struct Main {};
struct Scene {
  ID id{ID_SCE};
  ID *world = nullptr;
  Object *camera = nullptr;
};
struct LayerCollection;
namespace deg {
namespace patch { struct Snapshot; }
struct Depsgraph;
}
struct ViewLayer {
  const char *name = "ViewLayer";
  std::function<void(deg::Depsgraph &, deg::patch::Snapshot &)> scan;
  ID *missing_input = nullptr;
};
namespace deg {
constexpr int DEG_ID_LINKED_DIRECTLY = 0;
struct Relation;
struct ComponentNode;
struct IDNode;
enum class NodeType { OPERATION, NTREE_OUTPUT, SHADING, TRANSFORM, LAYER_COLLECTIONS, HIERARCHY };
enum class OperationCode { VIEW_LAYER_EVAL, OBJECT_FROM_LAYER_ENTRY, MATERIAL_UPDATE, NTREE_OUTPUT, OTHER };
inline const char *operationCodeAsString(OperationCode) { return "op"; }
struct Node {
  using Relations = Vector<Relation *>;
  NodeType type = NodeType::OPERATION;
  Relations outlinks, inlinks;
};
struct Relation {
  Node *from, *to;
  const char *name;
  int flag;
};
struct OperationNode : Node {
  ComponentNode *owner;
  OperationCode opcode;
  const char *name = "";
  int name_tag = 0;
};
struct ComponentNode {
  IDNode *owner;
  NodeType type = NodeType::SHADING;
  const char *name = "";
  Vector<OperationNode *> operations;
  OperationNode *get_entry_operation() { return operations.first(); }
  OperationNode *get_exit_operation() { return operations.last(); }
  OperationNode *find_operation(OperationCode code, const char * = "", int = 0)
  {
    return operations.first()->opcode == code ? operations.first() : nullptr;
  }
};
struct IDNode {
  ID *id_orig;
  int id_type;
  uint32_t id_orig_session_uid;
  bool has_base = false, is_visible_on_build = false;
  Map<int, ComponentNode *> components;
  ComponentNode *find_component(NodeType, const char * = "") { return components.at(0); }
};
struct PrunedLink { Relation *edge; };
struct Depsgraph {
  Main *bmain = nullptr;
  Scene *scene = nullptr;
  ViewLayer *view_layer = nullptr;
  int mode = 0;
  Scene *scene_cow = nullptr;
  ID *patch_scene_binding = nullptr;
  std::unique_ptr<patch::Snapshot> patch_snapshot;
  patch::Snapshot *patch_probe = nullptr;
  Map<const ID *, IDNode *> id_hash;
  Vector<IDNode *> id_nodes;
  Vector<ID *> flag_users;
  std::function<void(ID *)> on_build;
  Depsgraph() = default;
  Depsgraph(Main *m, Scene *s, ViewLayer *v, int mode)
      : bmain(m), scene(s), view_layer(v), mode(mode) {}
  Map<ComponentNode *, Vector<PrunedLink>> patch_pruned;
  IDNode *find_id_node(const ID *id) const;
};
struct DepsgraphBuilderCache {};
class DepsgraphRelationBuilder {
 protected:
  Depsgraph *graph_;
  Set<ID *> built_map_;
 public:
  DepsgraphRelationBuilder(Main *, Depsgraph *g, DepsgraphBuilderCache *) : graph_(g) {}
  virtual void build_object(Object *) {}
  virtual void build_nodetree(bNodeTree *) {}
  void begin_build() {}
  void build_id(ID *id)
  {
    graph_->find_id_node(id);
    if (built_map_.add(id) && graph_->on_build)
      graph_->on_build(id);
  }
  void build_view_layer(Scene *scene, ViewLayer *view_layer, int);
  void build_object_from_view_layer_base(Object *ob)
  {
    graph_->flag_users.append(&ob->id);
    build_id(&ob->id);
    build_object(ob);
  }
  void build_copy_on_write_relations() {}
  void build_driver_relations()
  {
    if (ID *id = graph_->view_layer->missing_input)
      build_id(id);
  }
  virtual void build_object_instance_collection(Object *) {}
  virtual void build_idproperties(IDProperty *) {}
  virtual void build_view_layer_collections(ViewLayer *) {}
  virtual void build_collection(LayerCollection *, Collection *c)
  {
    for (auto &member : c->gobject)
      build_object(member.ob);
  }
};
}  // namespace deg
}  // namespace blender
