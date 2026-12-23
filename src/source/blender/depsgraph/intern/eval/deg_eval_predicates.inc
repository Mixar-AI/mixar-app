/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

bool is_metaball_object_operation(const OperationNode *operation_node)
{
  const ComponentNode *component_node = operation_node->owner;
  const IDNode *id_node = component_node->owner;
  /* This runs after the COPY_ON_EVAL stage which creates id_cow. */
  BLI_assert(id_node->id_cow);
  if (GS(id_node->id_cow->name) != ID_OB) {
    return false;
  }
  const Object *object = reinterpret_cast<const Object *>(id_node->id_cow);
  return object->type == OB_MBALL;
}

/* Simulation modifiers with sub-frames (fluid domain, dynamic paint canvas) perform direct updates
 * of other objects, which can cause race conditions over certain data (#115636). Unless and until
 * sub-steps are fully supported in depsgraph evaluation such objects must use single-threaded
 * evaluation. */
bool is_modifier_subframe_operation(const OperationNode *operation_node)
{
  const ComponentNode *component_node = operation_node->owner;
  const IDNode *id_node = component_node->owner;
  /* This runs after the COPY_ON_EVAL stage which creates id_cow. */
  BLI_assert(id_node->id_cow);
  if (GS(id_node->id_cow->name) != ID_OB) {
    return false;
  }
  const Object *object = reinterpret_cast<const Object *>(id_node->id_cow);
  for (const ModifierData &md : object->modifiers) {
    if (md.type == eModifierType_Fluid) {
      const auto &fmd = reinterpret_cast<const FluidModifierData &>(md);
      if (fmd.type == MOD_FLUID_TYPE_DOMAIN) {
        return true;
      }
    }
    if (md.type == eModifierType_DynamicPaint) {
      const auto &dmd = reinterpret_cast<const DynamicPaintModifierData &>(md);
      if (dmd.type == MOD_DYNAMICPAINT_TYPE_CANVAS) {
        return true;
      }
    }
  }
  return false;
}

bool need_evaluate_operation_at_stage(DepsgraphEvalState *state,
                                      const OperationNode *operation_node)
{
  const ComponentNode *component_node = operation_node->owner;
  switch (state->stage) {
    case EvaluationStage::COPY_ON_EVAL:
      return (component_node->type == NodeType::COPY_ON_EVAL);

    case EvaluationStage::DYNAMIC_VISIBILITY:
      return operation_node->flag & OperationFlag::DEPSOP_FLAG_AFFECTS_VISIBILITY;

    case EvaluationStage::THREADED_EVALUATION:
      if (is_metaball_object_operation(operation_node)) {
        state->need_single_thread_pass = true;
        return false;
      }
      if (is_modifier_subframe_operation(operation_node)) {
        state->need_single_thread_pass = true;
        return false;
      }
      return true;

    case EvaluationStage::SINGLE_THREADED_WORKAROUND:
      return true;
  }
  BLI_assert_msg(0, "Unhandled evaluation stage, should never happen.");
  return false;
}
