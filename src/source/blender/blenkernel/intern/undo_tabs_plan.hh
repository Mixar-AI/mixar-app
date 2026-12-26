/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_tabs {

inline bool same_scene_data(Scene &, const UndoTabReuse::Runs &, int, SelectionPlan &, size_t);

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

static void restore_library_tags(Main &main, const UndoWalkIDs &walk, bool is_undo)
{
  /* Only owned archive members follow direct_link_id_restore_recalc.
   * Foreign IDs and ordinary placeholders keep their live directional tags. */
  for (const auto &packed : walk.packed) {
    ID &id = *packed.id;
    id.recalc |= packed.recalc | (is_undo ? id.recalc_up_to_undo_push : packed.up_to);
    if (id.id_type() == ID_OB && id_cast<Object *>(&id)->pose) {
      id.recalc |= ID_RECALC_GEOMETRY;
    }
    id.recalc_up_to_undo_push = packed.up_to;
  }
  /* As in memfile_undosys_step_decode, replay pending evaluation on retained
   * links before clearing accumulated tags. A placeholder never installs DNA. */
  auto visit_libraries = [&](auto visit) {
    for (Library &lib : main.libraries) {
      visit(lib.id);
    }
    for (ID *id : walk.linked_ids) {
      visit(*id);
      if (bNodeTree *tree = bke::node_tree_from_id(id)) {
        visit(tree->id);
      }
      if (id->id_type() == ID_SCE && id_cast<Scene *>(id)->master_collection) {
        visit(id_cast<Scene *>(id)->master_collection->id);
      }
    }
  };
  visit_libraries([&](ID &id) {
    if (id.recalc) {
      DEG_id_tag_update_ex(&main, &id, id.recalc);
    }
  });
  visit_libraries([](ID &id) { id.recalc_after_undo_push = 0; });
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

  bool stable_rows() const
  {
    return !structure.changed() && !rename && !slots.size && !values.reordered &&
           properties.patches.empty() && !render.changed && visibility.is_empty();
  }

  bool plain_move() const
  {
    if (!stable_rows() || !values.writes.empty() || !values.positions.empty() ||
        !selection.render.is_empty() || !selection.restrictions.is_empty())
    {
      return false;
    }
    bool moved = false;
    for (const auto &move : moves) {
      if (move.rays || move.visibility) {
        return false;
      }
      moved |= move.transform;
    }
    return moved || !selection.active.is_empty();
  }

  unsigned int scene_flags() const
  {
    if (!selection.changed()) {
      return 0;
    }
    const bool visibility_changed = !selection.restrictions.is_empty() || !selection.render.is_empty();
    return ID_RECALC_SELECT | ID_RECALC_SYNC_TO_EVAL |
           (visibility_changed ? ID_RECALC_BASE_FLAGS : 0);
  }

  /* A proved single-layer move changes only these bases. Keep the moved objects
   * in the layer pass too, even if their own transform tags already reach them. */
  bool tag_selection(Main &main, const unsigned int flags) const
  {
    static const bool enabled = [] {
      const char *mode = std::getenv("MIXAR_UNDO_GRAPH");
      return !mode || (std::strcmp(mode, "0") && std::strcmp(mode, "eager"));
    }();
    if (!enabled || !selection.changed() || !plain_move() || !scene->view_layers.is_single() ||
        moves.size() + selection.toggle.size() > 16)
    {
      return false;
    }
    ViewLayer *layer = scene->view_layers.first();
    Vector<Base *> bases = selection.toggle;
    for (const auto &move : moves) {
      Base *base = BKE_view_layer_base_find(layer, move.object);
      if (!base) {
        return false;
      }
      if (std::find(bases.begin(), bases.end(), base) == bases.end()) {
        bases.append(base);
      }
    }
    DEGBaseChanges hint(&scene->id, layer, bases, flags);
    hint.transform_restore = true;
    DEG_id_tag_update_ex(&main, &scene->id, flags);
    return true;
  }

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
