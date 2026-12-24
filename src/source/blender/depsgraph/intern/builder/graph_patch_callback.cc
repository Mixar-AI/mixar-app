/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch_callback.hh"
#include "graph_patch.hh"

#include "BKE_anim_data.hh"
#include "BKE_animsys.hh"
#include "DNA_action_types.h"
#include "DNA_anim_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "intern/node/deg_node_component.hh"

namespace blender::deg::patch {
namespace {
/* The pinned builders capture only pointers, indices and a bool by value.
 * Check the 64-bit capture-order ABI against independently known values on
 * BOTH sides. No padding or pointer read from a closure is interpreted.
 * An unrecognized layout is a verification failure, never a wildcard. */
bool matches(const Witness &w, const OperationNode &op, const Depsgraph &graph, int base)
{
  using Code = OperationCode;
  const IDNode *node = op.owner->owner;
  ID *cow = node->id_cow;
  if (sizeof(void *) != 8 || !w.target(w.call))
    return false;
  switch (op.opcode) {
    case Code::OBJECT_BASE_FLAGS:
      return base >= 0 && w.size == 32 && w.field(0, 0) && w.field(8, graph.scene_cow) &&
             w.field(16, cow) && w.field(24, base) && w.field(28, false);
    case Code::VIEW_LAYER_EVAL:
      return w.size == 16 && w.field(0, 0) && w.field(8, graph.scene_cow);
    case Code::VISIBILITY:
    case Code::COPY_ON_EVAL:
      return w.size == 8 && w.field(0, node);
    case Code::PARAMETERS_EVAL:
      return w.size == 16 && w.field(0, cow) && w.field(8, node->id_orig);
    case Code::MODIFIER: {
      const Object *ob = id_cast<Object *>(node->id_orig);
      for (auto [index, md] : ob->modifiers.enumerate()) {
        if (op.name == md.name)
          return w.size == 24 && w.field(0, node) && w.field(8, index) && w.field(16, &op);
      }
      return false;
    }
    case Code::DRIVER: {
      AnimData *adt = BKE_animdata_from_id(node->id_orig);
      if (!adt)
        return false;
      for (auto [index, curve] : adt->drivers.enumerate()) {
        if (curve.rna_path() == op.name && curve.array_index == op.name_tag)
          return w.size == 24 && w.field(0, cow) && w.field(8, int(index)) && w.field(16, &curve);
      }
      return false;
    }
    case Code::POSE_IK_SOLVER:
    case Code::POSE_SPLINE_IK_SOLVER:
    case Code::BONE_POSE_PARENT:
    case Code::BONE_CONSTRAINTS:
    case Code::BONE_DONE:
    case Code::BONE_SEGMENTS: {
      const Object *ob = id_cast<Object *>(node->id_orig);
      if (!ob->pose)
        return false;
      for (auto [index, channel] : ob->pose->chanbase.enumerate()) {
        if (op.owner->name != channel.name)
          continue;
        if (ELEM(op.opcode, Code::BONE_DONE, Code::BONE_SEGMENTS))
          return w.size == 16 && w.field(0, cow) && w.field(8, int(index));
        return w.size == 24 && w.field(0, graph.scene_cow) && w.field(8, cow) &&
               w.field(16, int(index));
      }
      return false;
    }
    default:
      if (w.size == 0)
        return true;
      if (w.size == 8)
        return w.field(0, cow);
      if (w.size == 16 && w.field(8, cow)) {
        return ELEM(node->id_type, ID_CF, ID_MC, ID_SO) ? w.field(0, graph.bmain) :
                                                          w.field(0, graph.scene_cow);
      }
      return false;
  }
}
}  // namespace

void ReboundDriver::operator()(blender::Depsgraph *graph) const
{
  BKE_animsys_eval_driver(graph, cow, index, curve);
}

/* The curve pointer is a binding, never evidence of a structural change.
 * ensure_operation_node uses the first curve for duplicate keys. */
bool resolve_drivers(Snapshot &s)
{
  Set<OperationNode *> bound;
  for (Binding &binding : s.bindings) {
    Row *row = s.find(binding.id);
    if (row && row->rebuilding)
      continue;
    ComponentNode *params = row && row->node ? row->node->find_component(NodeType::PARAMETERS) :
                                               nullptr;
    OperationNode *op = params ? params->find_operation(OperationCode::DRIVER,
                                                        binding.curve->rna_path(),
                                                        binding.curve->array_index) :
                                 nullptr;
    if (!op || op->is_noop()) {
      s.blame(binding.id);
      return false;
    }
    if (bound.add(op))
      binding.op = op;
  }
  return true;
}

void rebind_drivers(Snapshot &s)
{
  for (const Binding &binding : s.bindings)
    if (binding.op)
      binding.op->evaluate = ReboundDriver{
          binding.op->owner->owner->id_cow, binding.index, binding.curve};
}

bool same_callback(const OperationNode &a,
                   const OperationNode &b,
                   const Depsgraph &live,
                   const Depsgraph &reference,
                   int base)
{
  if (a.is_noop() || b.is_noop())
    return a.is_noop() == b.is_noop();
  const Witness *x = a.evaluate.target<Witness>(), *y = b.evaluate.target<Witness>();
  if (!x || !y)
    return false;
  const bool rebound = (a.opcode == OperationCode::OBJECT_BASE_FLAGS &&
                        x->call.target<ReboundBase>()) ||
                       (a.opcode == OperationCode::DRIVER && x->call.target<ReboundDriver>());
  return (x->target == y->target || rebound) && matches(*x, a, live, base) &&
         matches(*y, b, reference, base);
}
}  // namespace blender::deg::patch
