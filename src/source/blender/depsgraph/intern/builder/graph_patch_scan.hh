/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once
#include "BLI_vector_set.hh"
#include "graph_patch_prefetch.hh"
#include "graph_patch_properties.hh"

#include "BKE_idprop.hh"
#include "BKE_image.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_node.hh"
#include "BKE_node_runtime.hh"
#include "BKE_object.hh"

#include "DNA_action_types.h"
#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_curve_types.h"
#include "DNA_image_types.h"
#include "DNA_key_types.h"
#include "DNA_layer_types.h"
#include "DNA_node_tree_interface_types.h"

#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "deg_builder_cache.h"
#include "deg_builder_nodes.h"
#include "deg_builder_relations.h"

#include "intern/depsgraph.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {

inline bool plain(ID &id)
{
  return id.session_uid != MAIN_ID_SESSION_UID_UNSET && !id.lib && !id.override_library &&
         !BKE_image_user_id_has_animation(&id);
}

inline bool plain_sockets(const ListBaseT<bNodeSocket> &sockets)
{
  for (const bNodeSocket &socket : sockets) {
    if (has_links(socket.prop) || ELEM(socket.type,
                                       SOCK_OBJECT,
                                       SOCK_IMAGE,
                                       SOCK_COLLECTION,
                                       SOCK_TEXTURE,
                                       SOCK_MATERIAL,
                                       SOCK_FONT,
                                       SOCK_SCENE,
                                       SOCK_MASK,
                                       SOCK_SOUND))
    {
      return false;
    }
  }
  return true;
}

/* The direct grammar and the residual builder share a single encounter order.
 * Any recursive call inside Blender's builder stays entirely in the residual graph. */
class Scan final : public DepsgraphNodeBuilder, public PropertyWalk {
  ReadAhead<Base> future;
  int seen = 0;
  Set<bNodeTree *> checked;

  void target(ID &id) override;
  void material(Material &ma);
  void mesh(Mesh &me, bool user);
  void curve(Curve &cu);
  void action(bAction &act);
  void image(ID &id);

  /* A still reachable input can lose its last indirect caller. Keep
   * using the stock builder for that input so both certificates describe
   * the same boundary. Never seed a dependency absent from today's walk. */
  bool pinned(ID &id) const
  {
    const int i = previous ? previous->index.find(&id) : -1;
    return i >= 0 && previous->rows[i].shape.kind == Kind::Opaque &&
           previous->rows[i].shape.uid == id.session_uid;
  }

  bool shader_supported(bNodeTree *tree, int depth = 0)
  {
    if (!tree || s.find(&tree->id) || checked.contains(tree)) {
      return true;
    }
    if (depth > 64 || !plain(tree->id) || animation(tree->adt) || tree->type != NTREE_SHADER ||
        (tree->runtime->runtime_flag & NTREE_RUNTIME_FLAG_HAS_IMAGE_ANIMATION))
    {
      return false;
    }
    tree->ensure_interface_cache();
    for (auto *socket : tree->interface_inputs()) {
      if (has_links(socket->properties))
        return false;
    }
    for (auto *socket : tree->interface_outputs()) {
      if (has_links(socket->properties))
        return false;
    }
    for (const bNode *node : tree->all_nodes()) {
      if (s.expired()) {
        error = "budget";
        return false;
      }
      if (has_links(node->prop) || !plain_sockets(node->inputs) || !plain_sockets(node->outputs)) {
        return false;
      }
      if (!node->id)
        continue;
      if (node->id->id_type() == ID_IM && (node->is_type("ShaderNodeTexImage"_ustr) ||
                                           node->is_type("ShaderNodeTexEnvironment"_ustr)))
      {
        if (!node->storage || !plain(*node->id) ||
            BKE_image_is_animated(id_cast<Image *>(node->id)))
        {
          return false;
        }
      }
      else if (!node->is_group() || node->id->id_type() != ID_NT ||
               !shader_supported(id_cast<bNodeTree *>(node->id), depth + 1))
      {
        return false;
      }
    }
    checked.add(tree);
    return true;
  }

  void shader(bNodeTree *tree)
  {
    if (!tree || s.find(&tree->id))
      return;
    if (pinned(tree->id)) {
      residual_roots.append(&tree->id);
      DepsgraphNodeBuilder::build_id(&tree->id);
      drain();
      return;
    }
    const int index = push(tree->id, Kind::Shader);
    properties(tree->id);
    const int start = s.slots.size();
    for (const bNode *node : tree->all_nodes()) {
      if (node->id)
        s.slots.append(node->id);
      if (node->is_type("ShaderNodeAttribute"_ustr)) {
        const auto *attr = static_cast<NodeShaderAttribute *>(node->storage);
        if (attr->type == SHD_ATTRIBUTE_VIEW_LAYER && STREQ(attr->name, "frame_current")) {
          ++s.rows[index].shape.attributes;
        }
      }
    }
    const int end = s.slots.size();
    s.rows[index].shape.first = start;
    s.rows[index].shape.count = end - start;
    for (int i = start; i < end; ++i) {
      ID *id = s.slots[i];
      if (s.find(id))
        continue;
      if (id->id_type() == ID_IM)
        image(*id);
      else
        shader(id_cast<bNodeTree *>(id));
    }
  }

  bool valid(Material **array, int count)
  {
    return count >= 0 && (!count || array);
  }

  void materials(int owner, Material **array, int count)
  {
    s.rows[owner].shape.first = s.slots.size();
    s.rows[owner].shape.count = count;
    for (int i = 0; i < count; ++i) {
      s.slots.append(array[i] ? &array[i]->id : nullptr);
    }
    for (int i = 0; i < count; ++i) {
      Material *ma = array[i];
      if (ma && !s.find(&ma->id))
        material(*ma);
    }
  }

  bool simple(Object &ob);

  int object(Object &ob, int base, int depth, bool visible) override
  {
    if (error)
      return -1;
    /* The property walk often captured this base already. Reuse a prior
     * ordinal only if today's row contains this exact object. */
    int hint = previous && base >= 0 && base < previous->base_rows.size() ?
                   previous->base_rows[base] :
                   -1;
    Row *row = hint >= 0 && hint < s.rows.size() && s.rows[hint].id == &ob.id ? &s.rows[hint] :
                                                                                s.find(&ob.id);
    if (row && row->shape.kind == Kind::Object) {
      row->shape.visible |= visible;
      if (depth && row->shape.parent == &ob)
        error = "parent_cycle";
      const int index = int(row - s.rows.data());
      if (row->instances_collection)
        collection(*ob.instance_collection, false, visible);
      return index;
    }
    /* The stock builders read the mode from the evaluated object at
     * execution time. Keep the same grammar across a mode switch. */
    if (row || depth > 128 ||
        (ob.parent &&
         (!ELEM(ob.parent->type, OB_MESH, OB_EMPTY, OB_ARMATURE, OB_CAMERA, OB_LAMP) ||
          (ob.parent->transflag & (OB_DUPLIVERTS | OB_DUPLIFACES | OB_DUPLIPARTS)))) ||
        (ob.type == OB_EMPTY && pinned(ob.id)) || !simple(ob))
    {
      if (s.expired()) {
        error = "budget";
        return -1;
      }
      if (!s.first_complex && ELEM(ob.type, OB_MESH, OB_EMPTY))
        s.first_complex = &ob.id;
      DepsgraphNodeBuilder::build_object(
          base, &ob, base < 0 ? DEG_ID_LINKED_INDIRECTLY : DEG_ID_LINKED_DIRECTLY, visible);
      if (base < 0)
        indirect.add(&ob);
      drain();
      return s.index.find(&ob.id);
    }
    const int index = push(ob.id, Kind::Object, ob.data, &ob);
    s.rows[index].shape.mode = uint32_t(ob.mode);
    s.rows[index].shape.visible = visible;
    s.rows[index].instances_collection = ob.instance_collection != nullptr;
    s.rows[index].no_adt = !ob.adt;
    if (ob.parent)
      object(*ob.parent, -1, depth + 1, visible);
    if (error)
      return -1;
    s.rows[index].shape.parent = ob.parent;
    /* The builder visits stack inputs before data and driver variables after
     * properties. Recursive discovery can grow both maps and the row array. */
    const bool inputs = (!ob.modifiers.is_empty() || !ob.constraints.is_empty() || ob.adt) &&
                        s.inputs.contains(&ob.id);
    if (inputs) {
      ID *group = s.inputs.lookup(&ob.id).group;
      if (group && !s.find(group)) {
        if (s.inputs.lookup(&ob.id).stock_group || pinned(*group)) {
          /* Match build_object_modifiers. Keep the group and everything
           * only it reaches in the ordered stock certificate. The copy,
           * its data and its action stay in the append/remove plan. */
          const bool parent_visible = is_parent_collection_visible_;
          is_parent_collection_visible_ = false;
          residual_roots.append(group);
          build_id(group);
          is_parent_collection_visible_ = parent_visible;
          drain();
          if (error)
            return -1;
        }
        else
          push(*group, Kind::GeometryTree);
      }
      const int count = s.inputs.lookup(&ob.id).before_data;
      const int mods = s.inputs.lookup(&ob.id).modifier_count;
      const bool saved = is_parent_collection_visible_;
      for (int i = 0; i < count && !error; ++i) {
        is_parent_collection_visible_ = i < mods ? false : saved;
        object(*s.inputs.lookup(&ob.id).targets[i], -1, depth + 1, false);
      }
      is_parent_collection_visible_ = saved;
      if (error)
        return -1;
    }
    materials(index, ob.mat, ob.totcol);
    if (error)
      return -1;
    if (ob.type == OB_CURVES_LEGACY)
      curve(*id_cast<Curve *>(ob.data));
    else if (ob.data)
      mesh(*id_cast<Mesh *>(ob.data), true);
    properties(ob.id);
    if (inputs) {
      const int count = s.inputs.lookup(&ob.id).targets.size();
      for (int i = s.inputs.lookup(&ob.id).before_data; i < count && !error; ++i)
        object(*s.inputs.lookup(&ob.id).targets[i], -1, depth + 1, false);
    }
    if (ob.adt && ob.adt->action) {
      action(*ob.adt->action);
    }
    if (ob.instance_collection) {
      collection(*ob.instance_collection, false, visible);
      s.instances.lookup_or_add(&ob.id, Vector<ID *>{&ob.instance_collection->id});
    }
    return index;
  }

 public:
  Vector<ID *> residual_roots;
  VectorSet<Object *> indirect;
  Scan(Depsgraph &probe, DepsgraphBuilderCache &cache, Snapshot &snapshot, const Snapshot *old)
      : DepsgraphNodeBuilder(probe.bmain, &probe, &cache),
        PropertyWalk(snapshot, is_parent_collection_visible_, old)
  {
  }

  /* Even when a constraint or a driver pulls an empty into the residual
   * graph, its collection is an ordinary root. Pin its instance list just
   * like a flat owner and keep the recursive collection out of the probe. */
  void build_object_instance_collection(Object *ob, bool visible) override
  {
    if (!ob->instance_collection || error)
      return;
    if (ob->type != OB_EMPTY || !ob->modifiers.is_empty()) {
      DepsgraphNodeBuilder::build_object_instance_collection(ob, visible);
      return;
    }
    drain();
    s.instances.lookup_or_add(&ob->id, Vector<ID *>{&ob->instance_collection->id});
    collection(*ob->instance_collection, false, visible);
  }

  void build_idproperties(IDProperty *prop) override
  {
    if (!prop || error || s.flat_properties.contains(prop))
      return;
    if (scene_ && (prop == scene_->id.properties || prop == scene_->id.system_properties)) {
      drain();
      property(scene_->id, prop);
      return;
    }
    if (has_links(prop)) {
      for (IDNode *node : graph_->id_nodes) {
        ID &owner = *node->id_orig;
        if ((owner.properties == prop || owner.system_properties == prop) &&
            ELEM(node->id_type, ID_SCE, ID_WO, ID_OB, ID_ME, ID_MA, ID_AC, ID_IM, ID_NT))
        {
          drain();
          property(owner, prop);
          return;
        }
      }
      DepsgraphNodeBuilder::build_idproperties(prop);
    }
  }

  void build_id(ID *id, bool visible = false) override
  {
    if (error)
      return;
    if (s.expired()) {
      if (id)
        s.blame(id);
      error = "budget";
      return;
    }
    DepsgraphNodeBuilder::build_id(id, visible);
  }

  void build_layer_collections(ListBaseT<LayerCollection> *roots) override
  {
    if (error)
      return;
    drain();
    for (LayerCollection &layer : *roots) {
      layers(layer, &scene_->id);
    }
  }

  /* A direct base may have been scanned before an opaque object pulls it indirectly.
   * Upgrade it in the probe too, before the relation pass tests for OBJECT_BASE_FLAGS. */
  void upgrade_bases()
  {
    for (IDNode *node : graph_->id_nodes) {
      if (s.expired())
        return;
      if (node->id_type != ID_OB || node->has_base)
        continue;
      Row &row = *s.find(node->id_orig);
      if (row.base < 0)
        continue;
      build_object_flags(row.base, id_cast<Object *>(row.id), DEG_ID_LINKED_DIRECTLY);
      node->has_base = true;
      node->linked_state = DEG_ID_LINKED_DIRECTLY;
      node->is_visible_on_build = true;
    }
  }

  void drain()
  {
    while (seen < graph_->id_nodes.size()) {
      ID &id = *graph_->id_nodes[seen++]->id_orig;
      if (Row *row = s.find(&id)) {
        /* A second expansion by a simulation or light linker pins the
         * collection and its closure. Keep the direct expansion bit separate
         * so we never subtract a layer edge for an opaque-only walk. */
        row->shape.locked = true;
      }
      else {
        const int index = push(id, Kind::Opaque);
        if (id.id_type() == ID_GR)
          s.rows[index].shape.visible = graph_->id_nodes[seen - 1]->is_visible_on_build;
        if (id.id_type() == ID_ME) {
          Mesh &mesh = *id_cast<Mesh *>(&id);
          Shape &shape = s.rows[index].shape;
          shape.first = s.slots.size();
          shape.count = mesh.totcol;
          for (int i = 0; i < mesh.totcol; ++i) {
            s.slots.append(mesh.mat[i] ? &mesh.mat[i]->id : nullptr);
          }
        }
      }
    }
  }

  bool is_object_visibility_animated(const Object *ob) override
  {
    /* A previous FCurve may have populated this owner's storage via a nested path. */
    if (error)
      return false;
    /* build_view_layer asks immediately after each enabled base. Reuse the
     * current capture's null AnimData check, but always consult the cache
     * for nested paths. Disabled bases can be queried before discovery. */
    const bool no_adt = !s.bases.is_empty() && s.bases.last() == &ob->id &&
                        s.rows[s.base_rows.last()].no_adt;
    if ((no_adt || !animation(ob->adt)) &&
        !cache_->animated_property_storage_map_.contains(&ob->id))
      return false;
    return DepsgraphNodeBuilder::is_object_visibility_animated(ob);
  }

  bool is_modifier_visibility_animated(const Object *ob, const ModifierData *md) override
  {
    const bool animated = DepsgraphNodeBuilder::is_modifier_visibility_animated(ob, md);
    if (animated)
      s.animated_stacks.add(const_cast<ID *>(&ob->id));
    return animated;
  }

  void build_driver(ID *id, FCurve *curve, int index) override
  {
    s.bindings.append({id, curve, index});
    DepsgraphNodeBuilder::build_driver(id, curve, index);
  }

  void build_object(int base, Object *ob, eDepsNode_LinkedState_Type state, bool visible) override
  {
    if (error)
      return;
    if ((base < 0 || !(base & 63)) && s.expired()) {
      s.blame(&ob->id);
      error = "budget";
      return;
    }
    if (base < 0) {
      DepsgraphNodeBuilder::build_object(base, ob, state, visible);
      return;
    }
    if (!base && s.member_rows.is_empty())
      future.start(BKE_view_layer_object_bases_get(view_layer_)->first(), s);
    future.step(ob, s);
    drain();
    const int index = object(*ob, base, 0, true);
    if (error || index < 0) {
      if (!error)
        error = "missing_base";
      s.blame(&ob->id);
      return;
    }
    Row &row = s.rows[index];
    if (row.base >= 0 || base != s.bases.size())
      error = "base_order";
    row.base = base;
    s.bases.append(row.id);
    s.base_rows.append(index);
    if (error)
      s.blame(&ob->id);
  }
};

}  // namespace blender::deg::patch
