/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* The display's expand argument, not the disclosure triangle, determines
 * what exists. Real object occurrences expand even when closed (icon rows).
 * ObjectsChildrenBuilder adds unexpanded aliases separately. They have no
 * content bindings and are covered by the object and membership keys. */
class ChildReplay final : public AbstractTreeDisplay {
 public:
  explicit ChildReplay(SpaceOutliner &space) : AbstractTreeDisplay(space)
  {
    replay_ = true;
  }

  ListBaseT<TreeElement> build_tree(const TreeSourceData &) override
  {
    BLI_assert_unreachable();
    return {};
  }

  bool capture(Object &ob, LeafHistory::Input &key, TreeElement *row = nullptr)
  {
    /* These two expanders use temporary back-links to reparent children.
     * Restore them before releasing any private rows. */
    Vector<std::pair<void **, void *>> temps;
    if (ob.type == OB_ARMATURE && ob.data) {
      auto &arm = *reinterpret_cast<bArmature *>(ob.data);
      if (arm.edbo) {
        for (EditBone &bone : *arm.edbo) {
          temps.append({&bone.temp.p, bone.temp.p});
        }
      }
      else if (ob.pose && (ob.mode & OB_MODE_POSE)) {
        for (bPoseChannel &channel : ob.pose->chanbase) {
          temps.append({&channel.temp, channel.temp});
        }
      }
    }
    Vector<TreeElement *> rows;
    if (row) {
      auto collect = [&](auto &self, TreeElement &item) -> void {
        rows.append(&item);
        for (TreeElement &child : item.subtree) {
          if (child.store_elem->type != TSE_SOME_ID || child.idcode != ID_OB) {
            self(self, child);
          }
        }
      };
      collect(collect, *row);
      std::sort(rows.begin(), rows.end(), [](const TreeElement *a, const TreeElement *b) {
        return a->creation_index < b->creation_index;
      });
    }
    bindings_ = rows;
    creation_index_ = 0;
    binding_error_ = false;
    ListBaseT<TreeElement> roots{};
    TreeElement *root = add_id_element({.lb = &roots}, &ob.id);
    bindings_ = {};
    for (const auto &[slot, old] : temps) {
      *slot = old;
    }
    append(root->subtree, key, 1);
    outliner_free_tree(&roots);
    BLI_memarena_clear(row_storage_);
    return !binding_error_ && (!row || rows.size() == creation_index_);
  }

 private:
  static void append(const ListBaseT<TreeElement> &tree, LeafHistory::Input &key, int depth)
  {
    for (const TreeElement &te : tree) {
      const TreeStoreElem &store = *te.store_elem;
      const uint uid = TSE_IS_REAL_ID(&store) && store.id ? store.id->session_uid : 0;
      key.children.append({uid, depth,
                           int(store.type), te.idcode, te.index, te.name ? te.name : ""});
      append(te.subtree, key, depth + 1);
    }
  }
};

/* The common mesh expansion is exactly one data row and at most one
 * material. Everything with additional expansion inputs uses the real
 * typed builder. Only plain ID constructors can run on a worker. */
static bool simple_mesh(const Object &ob)
{
  if (ob.type != OB_MESH || !ob.data || ob.adt || ob.pose || ob.instance_collection ||
      !ob.modifiers.is_empty() || !ob.constraints.is_empty() || !ob.shader_fx.is_empty() ||
      !ob.greasepencil_modifiers.is_empty() || ob.totcol > 1 ||
      (ob.totcol && ob.mat[0]))
  {
    return false;
  }
  const auto &mesh = *reinterpret_cast<const Mesh *>(ob.data);
  return !mesh.adt && !mesh.key && mesh.vertex_group_names.is_empty() && mesh.totcol <= 1 &&
         (!mesh.totcol || !mesh.mat[0] || !mesh.mat[0]->adt);
}

static bool leaf_input(const LayerCollection &lc, Object &ob, LeafHistory::Input &key,
                       ChildReplay *replay, TreeElement *row = nullptr)
{
  key.layer = &lc;
  key.layer_uid = lc.collection->id.session_uid;
  key.parent_uid = ob.parent ? ob.parent->id.session_uid : 0;
  key.uid = ob.id.session_uid;
  key.name = ob.id.name;
  key.type = ob.type;
  key.data_uid = ob.data ? ob.data->session_uid : 0;
  key.library_uid = ob.id.lib ? ob.id.lib->id.session_uid : 0;
  key.overridden = ob.id.override_library != nullptr;
  if (!key.uid) {
    return false;
  }
  key.simple = simple_mesh(ob);
  if (!key.simple) {
    return !replay || replay->capture(ob, key, row);
  }
  auto &mesh = *reinterpret_cast<Mesh *>(ob.data);
  key.children.append({key.data_uid, 1, TSE_SOME_ID, ID_ME, 0, mesh.id.name + 2});
  if (mesh.totcol && mesh.mat[0]) {
    ID &id = mesh.mat[0]->id;
    key.children.append({id.session_uid, 2, TSE_SOME_ID, ID_MA, 0, id.name + 2});
  }
  return true;
}

static bool same_mesh(const LeafHistory::Input &key, const Object &ob)
{
  if (!simple_mesh(ob) || key.data_uid != ob.data->session_uid ||
      key.children[0].name != ob.data->name + 2)
  {
    return false;
  }
  const Mesh &mesh = *reinterpret_cast<const Mesh *>(ob.data);
  if (!mesh.totcol || !mesh.mat[0]) {
    return key.children.size() == 1;
  }
  const ID &id = mesh.mat[0]->id;
  return key.children.size() == 2 && key.children[1].uid == id.session_uid &&
         key.children[1].name == id.name + 2;
}
