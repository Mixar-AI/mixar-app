# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the two release boundaries without a running interpreter."""
from pathlib import Path
import runpy

HERE = Path(__file__).parent
BLENDER = HERE.parents[1] / "src/source/blender"
native = runpy.run_path(str(HERE / "test_undo_structural.py"))["native"]


def function(path, signature):
    source = (BLENDER / path).read_text()
    start = source.index(signature)
    return source[start:source.index("\n}", start) + 2] + "\n"


def test_cached_views_share_one_acquisition(tmp_path):
    release = function("python/intern/bpy_undo.cc", "void BPY_undo_release_views(")
    batch = function("blenkernel/intern/undo_tabs_partial.cc", "void BKE_undo_tabs_batch_release_views(")
    native(tmp_path, r"""
#include <cassert>
#include <cstdio>
#include <span>
#include <vector>
#define WITH_PYTHON
template<class T> using Span = std::span<const T>;
template<class T> struct Vector : std::vector<T> {
  void append(T v) { this->push_back(v); }
  bool is_empty() const { return this->empty(); }
};
struct UndoProfile {
  static bool enabled() { return false; }
  void mark(const char *) {}
};
struct bNodeTree;
constexpr int ID_SCE = 1;
struct ID {
  void *py_instance = nullptr;
  int kind = 0;
  bNodeTree *tree = nullptr;
  int id_type() const { return kind; }
};
struct Collection { ID id; };
struct bNodeTree { ID id; };
struct Scene { ID id; Collection *master_collection; };
template<class T> T id_cast(ID *id) { return reinterpret_cast<T>(id); }
namespace bke { bNodeTree *node_tree_from_id(ID *id) { return id->tree; } }
using PyGILState_STATE = int;
int depth, acquisitions;
int PyGILState_Ensure()
{
  if (!depth)
    ++acquisitions;
  return depth++;
}
void PyGILState_Release(int prior) { assert(--depth == prior); }
std::vector<ID *> released;
void BKE_libblock_free_data_py(ID *id)
{
  assert(id->py_instance == id);
  int state = PyGILState_Ensure();
  released.push_back(id);
  PyGILState_Release(state);
}
""" + release + batch + r"""
int main()
{
  Collection master{};
  bNodeTree tree{};
  Scene scene{{nullptr, ID_SCE, &tree}, &master};
  ID cold[48]{}, untouched{};
  std::vector<ID *> owners{&scene.id};
  for (ID &id : cold)
    owners.push_back(&id);
  BKE_undo_tabs_batch_release_views(owners);
  assert(!depth && !acquisitions);
  for (ID *id : owners)
    id->py_instance = id;
  for (ID *id : {&tree.id, &master.id, &untouched})
    id->py_instance = id;
  BKE_undo_tabs_batch_release_views(owners);
  assert(!depth && acquisitions == 1 && released.size() == 51);
  assert(released[0] == &tree.id && released[1] == &master.id && released[2] == &scene.id);
  for (ID *id : released)
    assert(!id->py_instance);
  BKE_undo_tabs_batch_release_views(owners);
  assert(!depth && acquisitions == 1 && released.size() == 51 && untouched.py_instance);
}
""")
