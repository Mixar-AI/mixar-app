/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <cassert>
#include <cstdio>
#include <string>
#include <string_view>
#include <vector>

#define BLI_assert assert
#define BLI_assert_msg(a, msg) assert(a)
using StringRef = std::string_view;
using OperationCode = int;
using DepsEvalOperationCb = int;
struct Depsgraph {};
struct ComponentNode;
struct Owner { int id_orig = 0; };
static Owner id;
static int allocations = 0, live = 0;
struct OperationNode {
  ComponentNode *owner = nullptr;
  std::string name;
  int name_tag, evaluate, opcode;
  OperationNode() { ++live; }
  ~OperationNode() { --live; }
  std::string identifier() const { return name; }
};
enum class NodeType { OPERATION };
struct DepsNodeFactory {
  OperationNode *create_node(int, const char *, StringRef name) {
    auto *node = new OperationNode();
    node->name = name;
    return node;
  }
};
DepsNodeFactory *type_get_factory(NodeType) {
  static DepsNodeFactory factory;
  return &factory;
}
template<class V> struct Vector : std::vector<V> {
  void append(V v) { this->push_back(v); }
  V first() { return this->front(); }
  bool is_empty() { return this->empty(); }
};
template<class K, class V> struct Map {
  std::vector<K> keys;
  std::vector<V> vals;
  Map() { ++allocations; }
  void add(K key, V value) {
    keys.push_back(key);
    vals.push_back(value);
  }
  V lookup_default(K key, V fallback) const {
    for (size_t i = 0; i < keys.size(); ++i) {
      if (keys[i].opcode == key.opcode && keys[i].name == key.name &&
          keys[i].name_tag == key.name_tag) {
        return vals[i];
      }
    }
    return fallback;
  }
  void clear() { keys.clear(); vals.clear(); }
  auto size() { return keys.size(); }
  const auto &values() { return vals; }
};
struct ComponentNode {
  struct OperationIDKey {
    OperationCode opcode;
    StringRef name;
    int name_tag;
    OperationIDKey(int op, StringRef n, int tag) : opcode(op), name(n), name_tag(tag) {}
  };
  Owner *owner = &id;
  Map<OperationIDKey, OperationNode *> *operations_map;
  Vector<OperationNode *> operations;
  OperationNode *entry_operation, *exit_operation;
  bool possibly_affects_visible_id, affects_visible_id, is_user_modified;
  bool building_operations = true;
  ComponentNode();
  ~ComponentNode();
  std::string identifier() const { return ""; }
  OperationNode *find_operation(OperationIDKey) const;
  OperationNode *find_operation(OperationCode, StringRef, int) const;
  OperationNode *add_operation(const DepsEvalOperationCb &, OperationCode, StringRef, int);
  void clear_operations();
  OperationNode *get_entry_operation();
  OperationNode *get_exit_operation();
  void finalize_build(Depsgraph *);
};

// PRODUCTION_METHODS

int main()
{
  for (int i = 0; i < 30000; ++i) {
    ComponentNode c;
    assert(!c.get_entry_operation());
    auto *single = c.add_operation(0, 1, "", -1);
    assert(c.get_entry_operation() == single && c.get_exit_operation() == single);
    c.finalize_build(nullptr);
    assert(c.find_operation(1, "", -1) == single && c.operations.size() == 1);
  }
  assert(!live && !allocations);
  for (int finish = 0; finish < 2; ++finish) {
    ComponentNode c;
    std::string key = "bone";
    auto *a = c.add_operation(0, 1, key, 3);
    key[0] = 'x';
    auto *b = c.add_operation(0, 1, "bone", 4);
    auto *d = c.add_operation(0, 1, "face", 4);
    assert(!c.get_entry_operation() && !c.get_exit_operation());
    assert(c.find_operation(1, "bone", 3) == a);
    assert(c.find_operation(1, "bone", 4) == b);
    assert(c.find_operation(1, "face", 4) == d);
    if (finish) {
      c.finalize_build(nullptr);
      assert(!c.operations_map && c.operations.size() == 3);
      assert(c.find_operation(1, "bone", 4) == b);
    }
  }
  assert(!live && allocations == 2);
}
