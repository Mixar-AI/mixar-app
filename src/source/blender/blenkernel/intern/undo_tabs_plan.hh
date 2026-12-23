/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_tabs {

static const char *graph_check(Main &main, Scene &scene)
{
  bool found = false;
  for (ViewLayer &layer : scene.view_layers) {
    if (!BKE_view_layer_is_synced(layer)) {
      return "layer out of sync";
    }
    if (Depsgraph *graph = BKE_scene_get_depsgraph(&scene, &layer)) {
      if (DEG_get_bmain(graph) != &main || DEG_get_input_scene(graph) != &scene ||
          DEG_get_input_view_layer(graph) != &layer)
      {
        return "graph owner";
      }
      if (DEG_is_evaluating(graph) || !DEG_is_fully_evaluated(graph)) {
        return "graph pending";
      }
      found = true;
    }
  }
  return found ? nullptr : "no graph";
}

struct TransformPlan {
  struct Recalc : EvaluationTags {
    ID *id = nullptr;
  };
  Vector<Recalc> recalc;
  Vector<Translation> moves;
  SelectionPlan selection;
  PropertyPlan properties;
  RenderPatch render;
  ValuePlan values;
  StructurePlan structure;
  SlotPatch slots;
  std::string reason;
  Scene *scene = nullptr;
  ID *rename = nullptr;
  const char *name = nullptr;
  Set<Object *> visibility;
  int kept = 0;
  bool scene_run = false;

  bool stage_name(Main &main, ID &id, const char *target)
  {
    const char *next = target + offsetof(ID, name);
    if (rename || id.override_library || memcmp(id.name, next, 2) || !next[2] ||
        !memchr(next + 2, 0, sizeof(ID::name) - 2))
    {
      return false;
    }
    if (ID *other = BKE_libblock_find_name(&main, id.id_type(), next + 2)) {
      if (other != &id) {
        return false;
      }
    }
    /* An RNA path on a different owner may key on either name. */
    properties.schema.try_emplace(id.name + 2, "ID name");
    properties.schema.try_emplace(next + 2, "ID name");
    rename = &id;
    name = next + 2;
    return true;
  }
};

}  // namespace blender::undo_tabs
