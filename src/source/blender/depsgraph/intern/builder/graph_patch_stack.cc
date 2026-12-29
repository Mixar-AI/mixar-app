/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch_stack.hh"
#include "graph_patch.hh"

#include "BKE_constraint.h"
#include "BKE_deform.hh"
#include "BKE_fcurve_driver.h"
#include "BKE_lib_query.hh"
#include "BKE_modifier.hh"
#include "BKE_node.hh"
#include "BKE_node_runtime.hh"
#include "DNA_anim_types.h"
#include "DNA_constraint_types.h"
#include "DNA_meshdata_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_force_types.h"
#include "DNA_object_types.h"
#include "NOD_dependencies.hh"

namespace blender::deg::patch {
namespace {

struct Inputs : StackRecord {
  StackInputs links;
  Vector<std::pair<ID *, uint32_t>> flags;
  bool valid = true;

  void link(ID *id)
  {
    target(id);
    if (!id || id == links.group)
      return;
    if (id->id_type() != ID_OB || !id->session_uid) {
      valid = false;
      return;
    }
    links.targets.append(id_cast<Object *>(id));
  }
  void demand(Object *object, uint32_t flag)
  {
    if (object)
      flags.append_as(&object->id, flag);
  }
};

/* A copied modifier joins a shared stock-built group at its output.
 * Screen the modifier's own settings separately from the group graph. */
bool local_geometry(NodesModifierData &md, Inputs &in)
{
  bNodeTree *tree = md.node_group;
  if (md.bakes_num || has_links(md.settings_legacy.properties))
    return false;
  if (!tree)
    return true;
  if (tree->type != NTREE_GEOMETRY || animation(tree->adt) || tree->id.lib ||
      tree->id.override_library || !tree->id.session_uid || ID_MISSING(tree))
    return false;
  bool independent = true;
  BKE_library_foreach_ID_link(
      nullptr,
      &tree->id,
      [&](LibraryIDLinkCallbackData *item) {
        /* node_node_foreach_id also visits runtime->owner_tree. This cache
         * points back to the containing tree and emits no builder edge. */
        independent &= group_link_safe(
            &tree->id, *item->id_pointer, (item->cb_flag & IDWALK_CB_LOOPBACK) != 0);
        return IDWALK_RET_NOP;
      },
      nullptr,
      IDWALK_READONLY);
  const auto deps = nodes::gather_eval_dependencies_recursive(*tree);
  if (!group_boundary(deps, [](const ID &id) { return id.id_type() == ID_MA; }))
    return false;
  in.links.stock_group = !independent || !local_dependencies(deps);
  in.value(in.links.stock_group);
  in.value(deps.needs_own_transform);
  return true;
}

/* Only accept modifier builders that consume their inputs and don't create
 * operations on them. Record roles even if one of two targets is null. */
bool modifiers(Object &ob, Inputs &in)
{
  if (ob.modifiers.is_empty())
    return true;
  if (ob.type != OB_MESH)
    return false;
  bool geometry = false, check_empty_links = false;
  for (ModifierData &md : ob.modifiers) {
    if (has_links(md.system_properties))
      return false;
    in.modifier(md);
    switch (md.type) {
      case eModifierType_Subsurf:
      case eModifierType_Bevel:
      case eModifierType_Mirror:
      case eModifierType_Lattice:
      case eModifierType_Cast:
      case eModifierType_NormalEdit:
      case eModifierType_Screw:
      case eModifierType_SimpleDeform:
        break;
      case eModifierType_Displace: {
        const auto &displace = reinterpret_cast<DisplaceModifierData &>(md);
        if (displace.texture || displace.map_object)
          return false;
        /* Global-axis displacement depends on the owner's transform. */
        in.value(displace.direction);
        in.value(displace.space);
        break;
      }
      case eModifierType_Wave: {
        const auto &wave = reinterpret_cast<WaveModifierData &>(md);
        /* The time source is always present. No texture, mapping or
         * center dependency can cross this owner boundary. */
        if (wave.texture || wave.map_object || wave.objectcenter)
          return false;
        break;
      }
      case eModifierType_Nodes: {
        auto &nodes = reinterpret_cast<NodesModifierData &>(md);
        if (geometry || !local_geometry(nodes, in))
          return false;
        geometry = true;
        if (nodes.node_group)
          in.links.group = &nodes.node_group->id;
        break;
      }
      case eModifierType_Boolean: {
        auto &boolean = reinterpret_cast<BooleanModifierData &>(md);
        if (boolean.collection)
          return false;
        in.value(boolean.flag);
        break;
      }
      case eModifierType_Hook:
        in.name(reinterpret_cast<HookModifierData &>(md).subtarget);
        break;
      case eModifierType_Curve:
        in.demand(reinterpret_cast<CurveModifierData &>(md).object, DAG_EVAL_NEED_CURVE_PATH);
        break;
      case eModifierType_Array: {
        auto &array = reinterpret_cast<ArrayModifierData &>(md);
        in.demand(array.curve_ob, DAG_EVAL_NEED_CURVE_PATH);
        break;
      }
      case eModifierType_Shrinkwrap: {
        auto &wrap = reinterpret_cast<ShrinkwrapModifierData &>(md);
        in.value(wrap.shrinkType);
        if (wrap.shrinkType == MOD_SHRINKWRAP_TARGET_PROJECT) {
          in.demand(wrap.target, DAG_EVAL_NEED_SHRINKWRAP_BOUNDARY);
          in.demand(wrap.auxTarget, DAG_EVAL_NEED_SHRINKWRAP_BOUNDARY);
        }
        break;
      }
      case eModifierType_Armature: {
        auto &arm = reinterpret_cast<ArmatureModifierData &>(md);
        in.value(arm.deformflag);
        const auto *groups = BKE_object_defgroup_list(&ob);
        in.value(BLI_listbase_count(groups));
        for (const bDeformGroup &group : *groups)
          in.name(group.name);
        break;
      }
      default: {
        const ModifierTypeInfo *type = BKE_modifier_get_info(md.type);
        /* Without these callbacks a modifier contributes just its named
         * stack operation. Simulation and particle stacks are screened by
         * Scan::simple and by the link walk below. */
        if (!type || type->update_depsgraph || type->depends_on_time ||
            ELEM(md.type,
                 eModifierType_Collision,
                 eModifierType_ParticleSystem,
                 eModifierType_Cloth,
                 eModifierType_DynamicPaint,
                 eModifierType_Fluid,
                 eModifierType_Softbody,
                 eModifierType_Nodes))
          return false;
        check_empty_links |= type->foreach_ID_link != nullptr;
        break;
      }
    }
  }
  BKE_modifiers_foreach_ID_link(
      &ob,
      [](void *data, Object *, ID **id, LibraryForeachIDCallbackFlag) {
        static_cast<Inputs *>(data)->link(*id);
      },
      &in);
  /* Object-valued modifier sockets can request arbitrary geometry masks.
   * A generic link callback is harmless only if it found no actual ID. */
  return in.valid && (!(geometry || check_empty_links) || in.links.targets.is_empty());
}

bool constraints(Object &ob, Inputs &in)
{
  in.value(BLI_listbase_count(&ob.constraints));
  for (bConstraint &con : ob.constraints) {
    if (!con.data || con.space_object ||
        !ELEM(con.type,
              CONSTRAINT_TYPE_LOCLIKE,
              CONSTRAINT_TYPE_ROTLIKE,
              CONSTRAINT_TYPE_SIZELIKE,
              CONSTRAINT_TYPE_TRANSLIKE,
              CONSTRAINT_TYPE_LOCLIMIT,
              CONSTRAINT_TYPE_ROTLIMIT,
              CONSTRAINT_TYPE_SIZELIMIT,
              CONSTRAINT_TYPE_CHILDOF,
              CONSTRAINT_TYPE_TRACKTO,
              CONSTRAINT_TYPE_LOCKTRACK,
              CONSTRAINT_TYPE_DAMPTRACK,
              CONSTRAINT_TYPE_FOLLOWPATH,
              CONSTRAINT_TYPE_CLAMPTO,
              CONSTRAINT_TYPE_SHRINKWRAP,
              CONSTRAINT_TYPE_GEOMETRY_ATTRIBUTE,
              CONSTRAINT_TYPE_TRANSFORM))
      return false;
    in.value(con.type);
    in.value(con.flag);
    in.value(con.ownspace);
    in.value(con.tarspace);
    in.name(con.name);
    ListBaseT<bConstraintTarget> targets{};
    in.value(BKE_constraint_targets_get(&con, &targets));
    for (bConstraintTarget &target : targets) {
      /* Bone and vertex group constraints can also write masks on another owner. */
      if (target.subtarget[0])
        in.valid = false;
      in.value(target.tar ? target.tar->id.session_uid : 0u);
      if (con.type == CONSTRAINT_TYPE_SHRINKWRAP) {
        const auto &wrap = *static_cast<const bShrinkwrapConstraint *>(con.data);
        in.value(wrap.shrinkType);
        if (target.tar && target.tar->type == OB_MESH &&
            wrap.shrinkType == MOD_SHRINKWRAP_TARGET_PROJECT)
          in.demand(target.tar, DAG_EVAL_NEED_SHRINKWRAP_BOUNDARY);
      }
    }
    BKE_constraint_targets_flush(&con, &targets, true);
  }
  BKE_constraints_id_loop(
      &ob.constraints,
      [](bConstraint *, ID **id, bool, void *data) { static_cast<Inputs *>(data)->link(*id); },
      IDWALK_NOP,
      &in);
  return in.valid;
}

bool drivers(Object &ob, Inputs &in)
{
  if (!ob.adt || ob.adt->drivers.is_empty())
    return true;
  if (!ob.adt->nla_tracks.is_empty() || ob.adt->action)
    return false;
  in.value(BLI_listbase_count(&ob.adt->drivers));
  for (FCurve &curve : ob.adt->drivers) {
    if (!curve.driver || !ELEM(curve.rna_path(), "location", "rotation_euler", "scale") ||
        curve.array_index < 0 || curve.array_index > 2)
      return false;
    in.name(curve.rna_path().c_str());
    in.value(curve.array_index);
    in.value(curve.driver->type);
    in.name(curve.driver->expression);
    in.value(BKE_driver_expression_depends_on_time(curve.driver));
    in.value(BLI_listbase_count(&curve.driver->variables));
    for (DriverVar &var : curve.driver->variables) {
      if (var.num_targets != 1 || !ELEM(var.type, DVAR_TYPE_SINGLE_PROP, DVAR_TYPE_TRANSFORM_CHAN))
        return false;
      DriverTarget &t = var.targets[0];
      if (!t.id || t.id == &ob.id || t.idtype != ID_OB || t.pchan_name[0])
        return false;
      in.value(var.type);
      in.name(var.name);
      in.value(t.flag);
      in.value(t.transChan);
      if (var.type == DVAR_TYPE_SINGLE_PROP) {
        if (!t.rna_path || !ELEM(StringRef(t.rna_path),
                                 "location[0]",
                                 "location[1]",
                                 "location[2]",
                                 "scale[0]",
                                 "scale[1]",
                                 "scale[2]",
                                 "rotation_euler[0]",
                                 "rotation_euler[1]",
                                 "rotation_euler[2]"))
          return false;
        in.name(t.rna_path);
      }
      in.link(t.id);
    }
  }
  return in.valid;
}
}  // namespace

bool stack_inputs(Object &ob, Snapshot &s, std::string &out)
{
  Inputs in;
  in.value(BLI_listbase_count(&ob.modifiers));
  if (!modifiers(ob, in))
    return false;
  in.links.modifier_count = in.links.targets.size();
  if (!constraints(ob, in))
    return false;
  in.links.before_data = in.links.targets.size();
  if (!drivers(ob, in))
    return false;
  if (ob.adt) {
    int i = 0;
    for (FCurve &curve : ob.adt->drivers)
      s.bindings.append({&ob.id, &curve, i++});
  }
  s.stock_group_users += in.links.stock_group;
  if (in.links.group || !in.links.targets.is_empty())
    s.inputs.add_new(&ob.id, std::move(in.links));
  for (auto [id, flags] : in.flags)
    s.demands.lookup_or_add(id, 0) |= flags;
  out = std::move(in.bytes);
  return true;
}

}  // namespace blender::deg::patch
