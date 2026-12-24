/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

enum TreeTraversalAction { TRAVERSE_CONTINUE, TRAVERSE_SKIP_CHILDS };
enum { ID_GR, ID_SCE };
#define ID_IS_OVERRIDE_LIBRARY_REAL(id) false
#define ID_IS_OVERRIDE_LIBRARY_HIERARCHY_ROOT(id) false
#undef ELEM
#define ELEM(a, b, c) ((a) == (b) || (a) == (c))
struct ObjectEditData {
  struct : std::set<Object *> {
    void add(Object *ob)
    {
      insert(ob);
    }
  } objects_set;
  bool is_liboverride_hierarchy_root_allowed = false, is_liboverride_allowed = false;
};
// DELETE_COLLECTOR

void replay_unreported()
{
  enum Writer { LocalView, CollectionHide, PythonHide, MarkerCamera, Addon };
  for (Writer writer : {LocalView, CollectionHide, PythonHide, MarkerCamera, Addon}) {
    Object a{{1}}, b{{2}}, c{{3}}, camera{{4}};
    Base bases[] = {{BASE_SELECTED, &a}, {BASE_SELECTED, &b}, {0, &c}, {0, &camera}};
    ViewLayer layer;
    Runtime rt;
    rt.tree.resize(4);
    MixarTree idx;
    for (int i = 0; i < 4; ++i) {
      layer.bases.append(&bases[i]);
      rt.tree[i].idcode = ID_OB;
      rt.tree[i].store.id = &bases[i].object->id;
      rt.tree[i].directdata = &bases[i];
    }
    link(rt.tree, nullptr, idx, true);
    mixar_index_objects(idx, rt.tree);
    SyncSelectTypes types;
    auto full = [&](Object *active) {
      SyncSelectActiveData data{active};
      short code = 0;
      bool reveal = false;
      outliner_sync_selection_to_outliner(&layer, nullptr, &rt.tree, &data, &types, &reveal, code);
      mixar_snapshot_bases(idx, layer);
      idx.active = active->id.session_uid;
    };
    full(&b);
    // No delta arrives for the first writer. The next click only knows about C.
    switch (writer) {
      case LocalView:
      case Addon:
        bases[0].flag = bases[1].flag = 0;
        break;
      case CollectionHide:
      case PythonHide:
        bases[0].flag = 1 << 8;
        bases[1].flag = 0;
        break;
      case MarkerCamera:
        bases[0].flag = bases[1].flag = 0;
        bases[3].flag = BASE_SELECTED;
        break;
    }
    bases[2].flag = BASE_SELECTED;
    idx.changes.append(3);
    assert(!mixar_check_bases(idx, layer));
    full(&c);
    // Use the pinned Delete collector with the operator's TSE_SELECTED filter.
    ObjectEditData deletion{};
    tree_iterator::all(rt.tree, [&](TreeElement *te) {
      if (TREESTORE(te)->flag & TSE_SELECTED) {
        outliner_collect_objects_to_delete(te, &deletion);
      }
    });
    assert(!deletion.objects_set.count(&a) && !deletion.objects_set.count(&b));
    assert(deletion.objects_set.count(&c));
    assert(deletion.objects_set.count(&camera) == (writer == MarkerCamera));
    bases[2].flag = 0;
    assert(mixar_check_bases(idx, layer));
    bases[2].flag = 4;
    assert(!mixar_check_bases(idx, layer));
    bases[2].flag = 0;
    std::swap(layer.bases[0], layer.bases[1]);
    assert(!mixar_check_bases(idx, layer));
    layer.bases.pop_back();
    assert(!mixar_check_bases(idx, layer));
  }
}
