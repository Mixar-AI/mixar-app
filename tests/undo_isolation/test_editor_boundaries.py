# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run editor decisions with small stand-ins for Main and window jobs."""
import os
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[2]
B = ROOT / "src/source/blender"
U = Path(os.environ.get("MIXAR_UPSTREAM_DIR", ROOT / "upstream")) / "source/blender"
native = runpy.run_path(str(ROOT / "tests/test_outliner_delta.py"))["run_cpp"]


def source(path):
    f = B / path
    return (f if f.exists() else U / path).read_text()


def test_chain_matches_immediate_unlink(tmp_path):
    src = source("editors/armature/armature_relations.cc")
    fix = src.split("static void joined_armature_fix_links(", 1)[1].split("\n}", 1)[0]
    chain = fix[fix.index("  Set<Object *>"):fix.index("  for (Object *ob : owners)")]
    assign = fix[fix.index("      if (!skip_reparenting"):fix.index("      DEG_id_tag_update_ex")]
    native(tmp_path, r"""
#include <algorithm>
#include <array>
#include <cassert>
#include <set>
template<typename T> struct Set : std::set<T> {
  void add(T t) {this->insert(t);}
  bool contains(T t) const {return this->count(t);}
};
struct Object {Object *parent = nullptr;};
struct Batch {
  Set<Object *> dead;
  bool removed(Object *ob) const {return dead.contains(ob);}
};
void simulate(Object *tarArm, Object *srcArm, Object *end, const Batch &batch) {
""" + chain + """
  for (Object *ob = tarArm; ob != end; ++ob) {
    if (!batch.removed(ob) && ob->parent == srcArm) {
""" + assign + r"""
    }
  }
}
int main() {
  // Every subset and order of removals along the active ancestor chain.
  std::array<int, 6> order{1,2,3,4,5,6};
  do {
    for (int count = 1; count <= 6; ++count) {
      Object objs[8];
      int expected[8] = {1,2,3,4,5,6,-1,3};
      for (int i=0; i<8; ++i) if (expected[i]>=0) objs[i].parent = objs+expected[i];
      Batch batch;
      for (int i=0; i<count; ++i) {
        int src = order[i];
        simulate(objs, objs+src, objs+8, batch);
        std::set<int> ancestors;
        for (int p=0; p>=0; p=expected[p]) ancestors.insert(p);
        for (int j=0; j<8; ++j)
          if (expected[j]==src) expected[j] = ancestors.count(j) ? -1 : 0;
        batch.dead.add(objs+src);
      }
      for (int i=0; i<8; ++i) if (!batch.removed(objs+i)) {
        auto *p = objs[i].parent;
        assert((!p || batch.removed(p) ? -1 : int(p-objs)) == expected[i]);
      }
    }
  } while (std::next_permutation(order.begin(), order.end()));
}
""")


def test_render_preflight_before_first_scene_switch(tmp_path):
    src = source("python/intern/bpy_rna_id_collection.cc").split("static PyObject *bpy_batch_remove")[1]
    checks = src[src.index("  Vector<Scene *> scenes;"):src.index("    bContext *C = BPY_context_get()")]
    native(tmp_path, r"""
#include <cassert>
#include <string>
#include <vector>
enum {ID_SCE, ID_OB, ID_LP, OB_LIGHTPROBE, LIGHTPROBE_TYPE_VOLUME, WM_JOB_TYPE_RENDER};
struct ID {int id_type() {return ID_SCE;}};
struct Scene {ID id;};
struct Object {int type; void *data;};
struct LightProbe {int type;};
template<class T> struct Vector : std::vector<T> {
 using std::vector<T>::vector;
 void append(T t) {this->push_back(t);}
 bool is_empty() {return this->empty();}
};
int PyExc_RuntimeError, switches = 0;
std::string error;
void PyErr_SetString(int, const char *msg) {error=msg;}
bool WM_jobs_has_running(void *wm, const void *owner, int type) {
  return owner == wm && type == WM_JOB_TYPE_RENDER;
}
void *remove_batch(Vector<ID *> ids_to_delete, Scene *wm) {
  bool baking = false;
""" + checks + r"""
    ++switches;
  }
  return wm;
}
int main() {
 Scene a, b, c;
 assert(!remove_batch({&a.id,&b.id}, &b));
 assert(!switches && error.find("render")!=std::string::npos);
 assert(remove_batch({&a.id,&b.id}, &c) && switches==1);
}
""")


def test_modifier_cache_lifetime(tmp_path):
    code = source("editors/object/object_modifier.cc")
    segment = code[code.index("  ModifierSingleUsers single_users;"):code.index("    if (!modifier_apply(bmain,")]
    native(tmp_path, r"""
#include <cassert>
#include <vector>
enum { OB_MESH, OB_GREASE_PENCIL, NC_WINDOW };
struct Object {int type; int data = 2;};
struct PointerRNA {void *data;};
struct ModifierData {int type;};
struct ModifierTypeInfo {};
ModifierData *BKE_modifiers_findby_name(Object *, int) {static ModifierData md; return &md;}
const ModifierTypeInfo *BKE_modifier_get_info(int) {return nullptr;}
int ID_REAL_USERS(int n) {return n;}
void WM_event_add_notifier(int,int,void *) {}
void DEG_relations_tag_update(int *) {}
int generation, builds;
struct ModifierSingleUsers {
  int saved = -1;
  void make(int, int, Object &) {
    if (saved < 0) {saved=generation; ++builds;}
    assert(saved==generation);
  }
};
void apply(bool do_all_keyframes) {
  int C=0, name=0, *bmain=&C, *scene=&C;
  bool do_single_user=true;
  Object a{OB_MESH}, gp{OB_GREASE_PENCIL,1}, b{OB_MESH}, c{OB_MESH};
  std::vector<PointerRNA> objects{{&a},{&gp},{&b},{&c}};
""" + segment + r"""
    if (do_all_keyframes && ob->type == OB_GREASE_PENCIL) ++generation;
  }
}
int main() {
  apply(false); assert(builds==1);
  apply(true); assert(builds==3);
}
""")


def test_open_changes_invalidate_slice(tmp_path):
    edit = source("editors/space_outliner/outliner_edit.cc")
    drop = source("editors/space_outliner/outliner_dragdrop.cc")
    reveal = edit[edit.index("static bool outliner_open_back("):].split("\n}", 1)[0] + "\n}"
    show = edit[edit.rindex("static void outliner_show_active("):].split("\n}", 1)[0] + "\n}"
    expand = drop[drop.index("  if (BKE_collection_is_empty(data.to)"):].split("  Vector<", 1)[0]
    header = source("editors/space_outliner/outliner_intern.hh")
    index = header.split("struct MixarTree {")[1].split("\n};")[0]
    method = index[index.find("  void invalidate_layout("):] if "void invalidate_layout(" in index else ""
    native(tmp_path, r"""
#include <cassert>
#include <vector>
struct MixarTree {
  bool layout = true, sliced = true;
""" + method + r"""
};
struct ID {};
struct ARegion {};
struct Runtime {MixarTree *index;};
struct SpaceOutliner {Runtime *runtime;};
struct TreeStoreElem {ID *id; int flag=1;};
struct TreeElement {TreeElement *parent; TreeStoreElem store; std::vector<TreeElement> subtree;};
#define TREESTORE(te) (&(te)->store)
enum {TSE_CLOSED=1};
void outliner_set_coordinates(ARegion *,SpaceOutliner *) {}
bool BKE_collection_is_empty(int) {return true;}
""" + reveal + show + r"""
int main() {
  MixarTree idx;
  Runtime rt{&idx};
  SpaceOutliner space{&rt}, *space_outliner=&space;
  ID id;
  TreeElement parent{nullptr,{nullptr}}, child{&parent,{&id}};
  outliner_show_active(&space,nullptr,&child,&id);
  assert(!parent.store.flag && !idx.sliced && !idx.layout);
  idx = {};
  struct {int to; TreeElement *te;} data{1,&child};
""" + expand + r"""
  assert(!child.store.flag && !idx.sliced && !idx.layout);
}
""")
