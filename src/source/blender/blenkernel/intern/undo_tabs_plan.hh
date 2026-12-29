/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_tabs {

static bool project_owned(ID &, const UndoTabReuse::Runs &, size_t, size_t,
                          UndoTabReuse::Projection &, const MemFile *);

inline bool same_scene_data(Scene &, const UndoTabReuse::Runs &, int, SelectionPlan &, size_t);

static const char *graph_check(Main &main, Scene &scene, ViewLayer *context, bool &pending)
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
      if (DEG_is_evaluating(graph)) {
        return "graph evaluating";
      }
      if (!DEG_is_fully_evaluated(graph)) {
        const bool relations = DEG_relations_pending(graph);
        if (!context || (context == &layer && relations)) {
          return relations ? "graph relations pending" : "graph pending";
        }
        /* A broadcast queues work on hidden layers too. Value writes keep
         * graph inputs alive and add to the queue without consuming it. */
        pending = true;
      }
      found |= !context || context == &layer;
    }
  }
  return found ? nullptr : "no graph";
}

static void restore_library_tags(Main &main, const UndoWalkIDs &walk, bool is_undo,
                                 bool cursor_only = false)
{
  /* Only owned archive members follow direct_link_id_restore_recalc.
   * Foreign IDs and ordinary placeholders keep their live directional tags. */
  for (const auto &packed : walk.packed) {
    ID &id = *packed.id;
    if (cursor_only) {
      id.recalc_up_to_undo_push = packed.up_to;
      continue;
    }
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
    if (!cursor_only && id.recalc) {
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
  UndoTabReuse::Projection scene_data;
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
  bool cursor_only = false;

  /* Base.flag is the authored input. A hidden member may never run its
   * writeback, or carry another layer's output at the push. Only discard
   * the cache difference for an actual displayed Base. The Scene proof
   * independently validates every flag, object binding and restriction. */
  Vector<Base *> refresh;
  bool prove_move(const MemFileChunk &a, const MemFileChunk &b, Object &object,
                  Translation &move, size_t &bad, ViewLayer *context)
  {
    const short mask = selection.allows_hide(object) ? hidden_base_flags : 0;
    if (prove_translation(a, b, object, move, &bad, mask)) {
      return true;
    }
    if (!context || bad != offsetof(Object, base_flag)) {
      return false;
    }
    Base *base = BKE_view_layer_base_find(context, &object);
    constexpr short outputs = restriction_flags | BASE_HIDDEN | BASE_HOLDOUT | BASE_INDIRECT_ONLY;
    if (!base || base->object != &object ||
        !prove_translation(a, b, object, move, &bad, outputs))
    {
      return false;
    }
    /* Never enqueue an object selection update just for cached visibility.
     * Actual selection changes on Bases enter through selection.toggle. */
    move.selection = memcmp(&object.flag, move.target + offsetof(Object, flag), sizeof(short)) != 0;
    if (object.base_flag != short(base->flag)) {
      refresh.append(base);
    }
    return true;
  }

  void sync_displayed(ViewLayer *context, bool background) const
  {
    if (background && context && context->next) {
      for (Base &base : *BKE_view_layer_object_bases_get(context)) {
        base.object->base_flag = base.flag;
      }
      return;
    }
    for (Base *base : refresh) {
      base->object->base_flag = base->flag;
    }
  }

  /* The active graph copies Base.flag to Object.base_flag. A push from
   * another layer can save its selection bit even after switching back.
   * Keep the displayed layer's cache only when both values are accounted
   * for by synchronized bases. The Scene proof checks the bases themselves. */
  bool cached_selection(const Translation &move, ViewLayer *context) const
  {
    if (!context || scene->view_layers.is_single()) {
      return false;
    }
    const Object &object = *move.object;
    short saved;
    memcpy(&saved, move.target + offsetof(Object, base_flag), sizeof(saved));
    if ((saved ^ object.base_flag) != BASE_SELECTED ||
        memcmp(move.target + offsetof(Object, flag), &object.flag, sizeof(object.flag)))
    {
      return false;
    }
    bool displayed = false, alternate = false;
    for (ViewLayer &layer : scene->view_layers) {
      if (const Base *base = BKE_view_layer_base_find(&layer, move.object)) {
        if (&layer == context) {
          displayed = short(base->flag) == object.base_flag;
        }
        else {
          alternate |= short(base->flag) == saved;
        }
      }
    }
    return displayed && alternate;
  }

  bool selection_unchanged(ViewLayer *context) const
  {
    return !selection.changed() && std::all_of(moves.begin(), moves.end(), [&](const auto &move) {
      return !move.selection || cached_selection(move, context);
    });
  }

  /* Changing the cursor changes the interval for the next undo. Install
   * the target history words without queuing a replay of identical values.
   * Live recalc and work already queued in any graph remain untouched. */
  void advance(const UndoTabReuse &reuse)
  {
    auto history = [](ID &id, unsigned int up_to) {
      id.recalc_up_to_undo_push = up_to;
      id.recalc_after_undo_push = 0;
    };
    for (const auto &move : moves) {
      /* A retained selection cache also counts as a reused object. */
      kept += move.selection;
      history(move.object->id, move.target_tags);
    }
    for (const auto &item : recalc) {
      history(*item.id, item.target_tags);
    }
    for (const auto &item : values.trees) {
      history(item.tree->id, item.target_tags);
    }
    for (const auto &item : reuse.embedded_tags) {
      history(*item.id, item.up_to);
    }
    if (selection.tag_master) {
      history(scene->master_collection->id, selection.master.target_tags);
    }
    if (scene_run) {
      history(scene->id, selection.target_tags);
    }
  }

  void track_recalc(ID &id, const char *target, bool retained = true)
  {
    Recalc entry;
    entry.id = &id;
    entry.read(target);
    recalc.append(entry);
    kept += retained;
  }

  bool reload_image() const
  {
    for (const auto &item : recalc) {
      const ID &id = *item.id;
      if (id.id_type() == ID_IM &&
          ((id.recalc | id.recalc_up_to_undo_push | id.recalc_after_undo_push |
            item.target_tags | item.target_recalc) & ID_RECALC_SOURCE))
      {
        return true;
      }
    }
    return false;
  }

  bool stable_rows() const
  {
    return !structure.changed() && !rename && !slots.size && !values.reordered &&
           !render.changed && visibility.is_empty() &&
           std::all_of(properties.patches.begin(), properties.patches.end(),
                       [](const auto &patch) { return !patch->numbers.empty(); });
  }

  bool stable_layer() const
  {
    if (!stable_rows() || !values.positions.empty() || !selection.render.is_empty() ||
        !selection.restrictions.is_empty())
    {
      return false;
    }

    for (const auto &move : moves) {
      if (move.rays || move.visibility) {
        return false;
      }
    }
    return true;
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

  /* Directional Scene tags also accompany material and transform-only edits.
   * A proved unchanged layer has an empty selection delta. */
  bool tag_selection(Main &main, unsigned int flags, ViewLayer *context = nullptr) const
  {
    static const bool enabled = [] {
      const char *mode = std::getenv("MIXAR_UNDO_GRAPH");
      return !mode || (std::strcmp(mode, "0") && std::strcmp(mode, "eager"));
    }();
    if (!enabled || !stable_layer() || selection.active.size() > 1) {
      return false;
    }
    /* The hint names exactly one graph input. Another layer or a missing
     * base must take the ordinary scene flush. The graph rechecks generation,
     * evaluated bindings and every non-scene entry before filtering. */
    ViewLayer *layer = selection.active.is_empty() ? nullptr : selection.active[0].layer;
    for (Base *base : selection.toggle) {
      if (!layer) {
        for (ViewLayer &candidate : scene->view_layers) {
          if (BKE_view_layer_base_find(&candidate, base->object) == base) {
            layer = &candidate;
            break;
          }
        }
      }
      if (!layer || BKE_view_layer_base_find(layer, base->object) != base) {
        return false;
      }
    }
    if (!selection.changed()) {
      layer = context;
    }
    if (!layer || (context && layer != context)) {
      return false;
    }
    Vector<Base *> bases = selection.toggle;
    Set<Base *> seen;
    for (Base *base : bases) {
      seen.add(base);
    }
    for (const auto &move : moves) {
      if (!move.transform && !move.selection) {
        continue;
      }
      Base *base = BKE_view_layer_base_find(layer, move.object);
      if (!base) {
        return false;
      }
      if (seen.add(base)) {
        bases.append(base);
      }
    }
    DEGBaseChanges hint(&scene->id, layer, bases, flags);
    hint.transform_restore = true;
    hint.complete_restore = true;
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
