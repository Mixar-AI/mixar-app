/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>

#include "ANIM_action.hh"
#include "BKE_collection.hh"
#include "DNA_object_force_types.h"
#include "graph_patch_scan.hh"
#include "graph_patch_traversal.hh"
namespace blender::deg::patch {
bool Scan::simple(Object &ob)
{
  if (!ELEM(ob.type, OB_MESH, OB_EMPTY, OB_CURVES_LEGACY) ||
      !ob.greasepencil_modifiers.is_empty() || !ob.shader_fx.is_empty() ||
      !ob.particlesystem.is_empty() || (ob.pd && ob.pd->forcefield != PFIELD_NULL) ||
      ob.soft || ob.rigidbody_object ||
      ob.rigidbody_constraint || ob.pose || ob.track ||
      (ob.light_linking &&
       (ob.light_linking->receiver_collection || ob.light_linking->blocker_collection)) ||
      (ob.instance_collection && ob.type != OB_EMPTY) ||
      (ob.transflag & (OB_DUPLIVERTS | OB_DUPLIFACES | OB_DUPLIPARTS)) ||
      (ob.parent && ob.partype != PAROBJECT) || !plain(ob.id))
    return false;
  if (ob.type == OB_EMPTY)
    return !ob.data && !ob.totcol &&
           ((!ob.adt && ob.modifiers.is_empty() && ob.constraints.is_empty()) ||
            local_stack(ob, s));
  if (ob.type == OB_CURVES_LEGACY) {
    if (!ob.data || ob.data->id_type() != ID_CU_LEGACY)
      return false;
    Curve &cu = *id_cast<Curve *>(ob.data);
    return !cu.key && !cu.bevobj && !cu.taperobj && !cu.textoncurve &&
           !animation(cu.adt) && plain(cu.id) && valid(cu.mat, cu.totcol) &&
           valid(ob.mat, ob.totcol) && ob.modifiers.is_empty() && local_stack(ob, s);
  }
  if (!ob.data || ob.data->id_type() != ID_ME || !valid(ob.mat, ob.totcol))
    return false;
  if (!s.find(ob.data)) {
    Mesh &me = *id_cast<Mesh *>(ob.data);
    if (animation(me.adt) ||
        (me.key &&
         (!plain(me.key->id) || has_links(me.key->id.properties) ||
          has_links(me.key->id.system_properties))) ||
        me.texcomesh || !plain(me.id) ||
        !valid(me.mat, me.totcol))
      return false;
    if (me.key && animation(me.key->adt)) {
      std::string channels;
      if (!local_key(*me.key, s, channels))
        return false;
    }
  }
  return (!ob.adt && ob.modifiers.is_empty() && ob.constraints.is_empty()) || local_stack(ob, s);
}

void Scan::material(Material &ma)
{
  if (error || s.find(&ma.id))
    return;
  if (s.expired()) {
    error = "budget";
    return;
  }
  if (pinned(ma.id) || animation(ma.adt) || !plain(ma.id) || !shader_supported(ma.nodetree)) {
    if (error)
      return;
    if (!s.first_complex)
      s.first_complex = &ma.id;
    residual_roots.append(&ma.id);
    DepsgraphNodeBuilder::build_material(&ma);
    drain();
    return;
  }
  push(ma.id, Kind::Material, ma.nodetree);
  properties(ma.id);
  shader(ma.nodetree);
}

void Scan::action(bAction &act)
{
  if (s.find(&act.id))
    return;
  const int i = push(act.id, plain(act.id) ? Kind::Action : Kind::Root);
  /* The action owns TimeSrc -> Animation independently of any object slot. */
  s.rows[i].shape.attributes = act.wrap().is_empty();
  properties(act.id);
  for (TimeMarker &marker : act.markers) {
    if (has_links(marker.prop)) {
      error = "marker_links";
      s.blame(&act.id);
      return;
    }
  }
}

void Scan::image(ID &id)
{
  if (s.find(&id))
    return;
  /* A shared image can lose its last residual tree while still appearing
   * in a direct tree. Keep the same certificate as for a pinned group. */
  if (pinned(id)) {
    residual_roots.append(&id);
    DepsgraphNodeBuilder::build_id(&id);
    drain();
    return;
  }
  push(id, Kind::Image);
  properties(id);
}

/* build_object_data_geometry_datablock does not walk material slots until an object uses it. */
void Scan::mesh(Mesh &me, bool user)
{
  int i = s.index.find(&me.id);
  if (i < 0) {
    i = push(me.id, Kind::Mesh, me.key);
    properties(me.id);
    if (Key *key = me.key) {
      if (s.find(&key->id)) {
        error = "shared_key";
        return;
      }
      push(key->id, Kind::Key, &me.id);
      std::string &names = s.stacks.lookup_or_add_default(&key->id);
      for (const KeyBlock &block : key->block)
        names.append(block.name).push_back(0);
      if (animation(key->adt)) {
        std::string channels;
        if (!local_key(*key, s, channels)) {
          error = "key_action";
          return;
        }
        const size_t size = channels.size();
        names.append(channels);
        names.append(reinterpret_cast<const char *>(&size), sizeof(size));
        action(*key->adt->action);
      }
      else {
        names.append(sizeof(size_t), '\0');
      }
    }
  }
  if (user && s.rows[i].shape.kind == Kind::Mesh && !s.rows[i].shape.mesh_user) {
    s.rows[i].shape.mesh_user = true;
    materials(i, me.mat, me.totcol);
  }
}

void Scan::curve(Curve &cu)
{
  if (s.find(&cu.id))
    return;
  const int i = push(cu.id, Kind::Curve);
  properties(cu.id);
  materials(i, cu.mat, cu.totcol);
}

void Scan::target(ID &id)
{
  if (s.find(&id))
    return;
  switch (id.id_type()) {
    case ID_OB:
      object(*id_cast<Object *>(&id), -1, 0, false);
      return;
    case ID_ME: {
      Mesh &me = *id_cast<Mesh *>(&id);
      if (!animation(me.adt) && !me.key && !me.texcomesh && plain(id) &&
          valid(me.mat, me.totcol))
      {
        mesh(me, false);
        return;
      }
      break;
    }
    case ID_MA:
      material(*id_cast<Material *>(&id));
      return;
    case ID_AC:
      action(*id_cast<bAction *>(&id));
      return;
    case ID_IM:
      image(id);
      return;
    case ID_NT: {
      bNodeTree *tree = id_cast<bNodeTree *>(&id);
      if (shader_supported(tree)) {
        shader(tree);
        return;
      }
      break;
    }
    default:
      break;
  }
  /* Property roots use the same dispatch as both stock builders. Keep
   * non-flat owners and their recursive dependencies in the certificate. */
  if (!error && ELEM(id.id_type(), ID_NT, ID_ME, ID_WO, ID_LA, ID_CA)) {
    if (!s.first_complex)
      s.first_complex = &id;
    residual_roots.append(&id);
    build_id(&id);
    drain();
    return;
  }
  s.blame(&id);
  if (!error)
    error = "property_target";
}

namespace {
/* Collection geometry also includes hidden nested instancers. The visible
 * object dependency walk alone cannot prove that this subgraph is acyclic. */
bool acyclic_collections(Snapshot &s)
{
  if (s.instances.is_empty())
    return true;
  Map<ID *, Vector<ID *>> children;
  for (auto [owner, child] : s.children)
    children.lookup_or_add_default(owner).append(child);
  Set<ID *> path, done;
  auto visit = [&](auto &self, ID *id, int depth) -> bool {
    if (done.contains(id))
      return true;
    if (depth >= 128 || !path.add(id)) {
      s.blame(id);
      return false;
    }
    if (const auto *list = children.lookup_ptr(id))
      for (ID *child : *list)
        if (!self(self, child, depth + 1))
          return false;
    path.remove(id);
    done.add(id);
    return true;
  };
  for (ID *id : children.keys())
    if (!visit(visit, id, 0))
      return false;
  return true;
}

}  // namespace

const char *capture(Depsgraph &graph, Snapshot &s)
{
  Scene &scene = *graph.scene;
  ViewLayer &layer = *graph.view_layer;
  Main &main = *graph.bmain;
  if (s.expired()) {
    s.first_complex = nullptr;
    s.blocker = nullptr;
    return "budget";
  }
  s.reset(graph.id_nodes.size() + 8);
  if (s.expired())
    return "budget";
  s.layer = &layer;
  s.layer_name = layer.name;
  s.probe = std::make_unique<Depsgraph>(&main, &scene, &layer, graph.mode);
  Depsgraph &probe = *s.probe;
  if (graph.patch_snapshot && graph.scene_cow)
    probe.patch_scene_binding = &graph.scene_cow->id;
  DepsgraphBuilderCache cache;
  Scan nodes(probe, cache, s, graph.patch_snapshot.get());
  nodes.begin_build();
  nodes.build_view_layer(&scene, &layer, DEG_ID_LINKED_DIRECTLY);
  if (nodes.error)
    return nodes.error;
  nodes.drain();
  if (nodes.error)
    return nodes.error;
  s.rows.first().shape.data = scene.world;
  s.rows.first().shape.parent = scene.camera;
  if (s.expired())
    return "budget";
  if (!acyclic_collections(s))
    return "instance_cycle";
  for (auto item : s.instances.items()) {
    auto *collection = id_cast<Collection *>(item.value.first());
    FOREACH_COLLECTION_VISIBLE_OBJECT_RECURSIVE_BEGIN (collection, ob, graph.mode) {
      if (!s.find(&ob->id) || ob == id_cast<Object *>(item.key)) {
        s.blame(item.key);
        return "instance_member";
      }
      item.value.append(&ob->id);
    }
    FOREACH_COLLECTION_VISIBLE_OBJECT_RECURSIVE_END;
    if (s.expired())
      return "budget";
  }
  nodes.upgrade_bases();
  if (s.expired())
    return "budget";
  if (const char *reason = memberships(s))
    return reason;
  if (s.expired())
    return "budget";
  /* Only residual bases have flag operations in the probe. */
  for (IDNode *node : probe.id_nodes) {
    if (node->has_base) {
      Row *row = s.find(node->id_orig);
      if (!row || row->base < 0 || row->base >= s.bases.size() ||
          s.bases[row->base] != node->id_orig) {
        s.blame(node->id_orig);
        s.mismatch = !row ? "untracked" : row->base < 0 ? "indirect" : "ordinal";
        return "residual_base";
      }
      s.residual_bases.append(row->base);
    }
  }
  std::sort(s.residual_bases.begin(), s.residual_bases.end());
  const double start = BLI_time_now_seconds();
  Relations relations(probe, cache, s);
  probe.patch_probe = &s;
  relations.begin_build();
  relations.build_view_layer(&scene, &layer, DEG_ID_LINKED_DIRECTLY);
  if (s.expired())
    return "budget";
  if (!relations.ordered_groups())
    return "group_order";
  for (Object *ob : nodes.indirect) {
    if (s.expired())
      return "budget";
    relations.build_object(ob);
  }
  for (ID *id : nodes.residual_roots) {
    if (s.expired())
      return "budget";
    relations.build_id(id);
  }
  if (s.expired())
    return "budget";
  relations.build_copy_on_write_relations();
  if (!s.expired())
    relations.build_driver_relations();
  probe.patch_probe = nullptr;
  int scanned = 0;
  for (Row &row : s.rows) {
    if (!(++scanned & 511) && s.expired())
      return "budget";
    if (row.shape.deep) {
      Row *layer = s.find(static_cast<const ID *>(row.shape.deep));
      if (layer->layer_member) {
        ID *collection = layer->id;
        if (row.shape.collection)
          s.memberships.append_as(row.id, collection);
        else
          row.shape.collection = collection;
      }
    }
    if (row.unresolved != 0) {
      s.blame(row.id);
      return "opaque_lookup";
    }
  }
  if (s.expired())
    return "budget";
  const char *error = seal(probe, s);
  s.residual_ms = (BLI_time_now_seconds() - start) * 1000;
  return error;
}

}  // namespace blender::deg::patch
