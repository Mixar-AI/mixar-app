/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "graph_patch.hh"
#include "deg_builder_relations.h"

#include "BKE_idprop.hh"
#include "DNA_collection_types.h"
#include "DNA_material_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {

/* Follow the relation builder, whose order differs from the node builder
 * (notably for Scene properties, drivers and recursively built parents).
 * Flat calls reserve positions only. Residual calls emit real operations. */
class Relations final : public DepsgraphRelationBuilder {
  Snapshot &s;
  Set<ID *> objects, deep, properties, shading;
  Collection *container = nullptr;

  /* Membership tests expect misses for flat IDs. Keep find_id_node()'s
   * unresolved accounting for actual stock relation lookups. */
  IDNode *residual_node(const ID *id) const
  {
    return graph_->id_hash.lookup_default(id, nullptr);
  }

  void visit(ID *source, ID *target, ID *user)
  {
    int offset = -1;
    if (IDNode *node = residual_node(source)) {
      ComponentNode *component = node->find_component(
          source->id_type() == ID_NT ? NodeType::NTREE_OUTPUT :
          source->id_type() == ID_MA ? NodeType::SHADING : NodeType::TRANSFORM);
      if (component && component->get_exit_operation())
        offset = component->get_exit_operation()->outlinks.size();
    }
    s.visits.append({source, target, user, offset});
  }

  void props(ID *id)
  {
    if ((id->properties || id->system_properties) && properties.add(id)) {
      if (id->properties && s.flat_properties.contains(id->properties))
        build_idproperties(id->properties);
      if (id->system_properties && s.flat_properties.contains(id->system_properties))
        build_idproperties(id->system_properties);
    }
  }

  /* build_material emits the owner edge on every call, but visits the
   * tree only once. Do not postpone a residual material to residual_roots:
   * that would put its group edges after all the residual object users.
   * Dispatch without an owner here, since visit() owns the omitted slot. */
  void shade(ID *id)
  {
    if (s.expired() || !shading.add(id))
      return;
    if (residual_node(id)) {
      build_id(id);
      return;
    }
    props(id);
    const Row *row = s.find(id);
    if (!row)
      return;
    const Shape &shape = row->shape;
    if (shape.kind == Kind::Material && shape.data) {
      if (Row *tree = s.find(static_cast<const ID *>(shape.data)))
        shade(tree->id);
    }
    if (shape.kind == Kind::Shader) {
      for (int i = 0; i < shape.count; ++i) {
        ID *input = s.slots[shape.first + i];
        shade(input);
        /* build_nodetree recurses before emitting each Group Node.
         * Repeated nodes in one user tree still emit distinct edges. */
        if (input->id_type() == ID_NT)
          visit(input, id, id);
      }
    }
  }

  void slots(ID *owner, ID *user)
  {
    const Row *row = s.find(owner);
    if (!row)
      return;
    for (int i = 0; i < row->shape.count; ++i) {
      if (ID *ma = s.slots[row->shape.first + i]) {
        visit(ma, owner, user);
        shade(ma);
      }
    }
  }

  void expand(Collection *c)
  {
    if (s.expired() || !deep.add(&c->id))
      return;
    props(&c->id);
    for (CollectionObject &member : c->gobject) {
      if (s.expired())
        return;
      build_object(member.ob);
      s.layer_order.append_as(&c->id, &member.ob->id);
    }
    for (CollectionChild &child : c->children)
      expand(child.collection);
  }

  void flat(Object &ob)
  {
    if (s.expired() || !objects.add(&ob.id))
      return;
    if (ob.parent) {
      build_object(ob.parent);
      visit(&ob.parent->id, &ob.id, &ob.id);
    }
    const StackInputs *inputs = s.inputs.lookup_ptr(&ob.id);
    /* Modifier ID traversal precedes constraints and material slots. The
     * direct geometry grammar excludes other modifier targets. A group
     * can itself reach a material before its first ordinary slot. */
    if (inputs && inputs->group && residual_node(inputs->group))
      shade(inputs->group);
    if (inputs)
      for (int i = 0; i < inputs->before_data; ++i)
        build_object(inputs->targets[i]);
    props(&ob.id);
    if (inputs)
      for (int i = inputs->before_data; i < inputs->targets.size(); ++i)
        build_object(inputs->targets[i]);
    if (ob.data) {
      slots(&ob.id, &ob.id);
      props(ob.data);
      slots(ob.data, &ob.id);
    }
    if (ob.instance_collection)
      expand(ob.instance_collection);
  }

 public:
  Relations(Depsgraph &probe, DepsgraphBuilderCache &cache, Snapshot &snapshot)
      : DepsgraphRelationBuilder(probe.bmain, &probe, &cache), s(snapshot)
  {
  }

  void build_nodetree(bNodeTree *tree) override
  {
    if (tree)
      shading.add(&tree->id);
    DepsgraphRelationBuilder::build_nodetree(tree);
  }

  /* The catch-up passes for indirect roots have no stock position. A
   * shader user first reached there cannot certify a group fan-out. */
  bool ordered_groups()
  {
    for (const Row &row : s.rows) {
      if (row.shape.kind != Kind::Shader && row.shape.kind != Kind::Opaque)
        continue;
      if (row.id->id_type() != ID_NT || shading.contains(row.id))
        continue;
      const auto *tree = id_cast<const bNodeTree *>(row.id);
      if (tree->type != NTREE_SHADER)
        continue;
      for (const auto *node : tree->all_nodes()) {
        if (node->id && node->is_group()) {
          s.blame(row.id);
          return false;
        }
      }
    }
    return true;
  }

  void build_object(Object *ob) override
  {
    /* A deep stock traversal emits the member immediately on return from
     * build_object. Recursive parents are not members of that collection. */
    Collection *owner = container;
    container = nullptr;
    if (residual_node(&ob->id))
      DepsgraphRelationBuilder::build_object(ob);
    else if (s.find(&ob->id))
      flat(*ob);
    if (owner)
      s.layer_order.append_as(&owner->id, &ob->id);
    container = owner;
  }

  void build_collection(LayerCollection *layer, Collection *c) override
  {
    Collection *saved = container;
    container = (layer || deep.add(&c->id)) ? c : nullptr;
    DepsgraphRelationBuilder::build_collection(layer, c);
    container = saved;
  }

  void build_idproperties(IDProperty *prop) override
  {
    if (!prop)
      return;
    /* Property targets are not necessarily members of the active collection. */
    Collection *saved = container;
    container = nullptr;
    if (!s.flat_properties.contains(prop)) {
      DepsgraphRelationBuilder::build_idproperties(prop);
      container = saved;
      return;
    }
    IDP_foreach_property(prop, IDP_TYPE_FILTER_ID, [&](IDProperty *item) {
      ID *id = static_cast<ID *>(item->data.pointer);
      if (!id || !s.find(id))
        return;
      if (id->id_type() == ID_OB)
        build_object(id_cast<Object *>(id));
      else if (id->id_type() == ID_GR)
        expand(id_cast<Collection *>(id));
      /* A light or world reached through a property can own the first
       * shader user too. Dispatch all probe roots at their stock visit. */
      else if (residual_node(id) || id->id_type() == ID_MA || id->id_type() == ID_NT ||
               id->id_type() == ID_IM)
        shade(id);
      else
        props(id);
    });
    container = saved;
  }

  void build_object_instance_collection(Object *ob) override
  {
    if (s.instances.contains(&ob->id))
      expand(ob->instance_collection);
    else
      DepsgraphRelationBuilder::build_object_instance_collection(ob);
  }

  void build_view_layer_collections(ViewLayer *) override
  {
    Set<ID *> visited;
    Set<std::pair<ID *, ID *>> parents;
    for (auto [id, parent] : s.hierarchy) {
      if (visited.add(id)) {
        props(id);
        for (CollectionObject &member : id_cast<Collection *>(id)->gobject) {
          if (s.expired())
            return;
          if (!s.find(&member.ob->id))
            continue;
          build_object(member.ob);
          s.layer_order.append_as(id, &member.ob->id);
        }
      }
      if (parents.add({id, parent}))
        s.layer_order.append_as(parent, id);
    }
  }
};
}  // namespace blender::deg::patch
