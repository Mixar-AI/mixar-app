/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

void graph_tag_ids_for_visible_update(Depsgraph *graph)
{
  if (!graph->need_tag_id_on_graph_visibility_update) {
    return;
  }

  const bool do_time = graph->need_tag_id_on_graph_visibility_time_update;
  Main *bmain = graph->bmain;

  /* NOTE: It is possible to have this function called with `do_time=false` first and later (prior
   * to evaluation though) with `do_time=true`. This means early output checks should be aware of
   * this. */
  /* MIXAR sparse evaluation begin. Refresh order even after an in-place patch. */
  auto &work = graph->time_source->work;
  auto &mapping = graph->time_source->layer.objects;
  mapping.clear();
  const bool project = !sparse::enabled("MIXAR_DEG_EVAL_FULL");
  const bool recover = project && work.rebuild_recalc && graph->is_active;
  work.rebuild_recalc = false;
  if (recover) {
    work.clear_all = false;
  }
  bool direct = true;
  int64_t order = 0;
  for (deg::IDNode *id_node : graph->id_nodes) {
    id_node->mixar_order = order++;
    if (recover) {
      const bool marked = id_node->mixar_recalc;
      id_node->mixar_recalc = false;
      if (marked || id_node->is_user_modified || id_node->is_cow_explicitly_tagged ||
          id_node->id_orig->recalc || id_node->id_cow->recalc)
      {
        work.touch(id_node);
      }
    }
    if (project && id_node->id_type == ID_OB && id_node->has_base) {
      mapping.push_back({id_node->id_orig, id_node->id_cow, id_node});
    }
    direct &= id_node->is_visible_on_build && id_node->is_enabled_on_eval;
    /* MIXAR sparse evaluation end */
    const ID_Type id_type = GS(id_node->id_orig->name);

    if (!id_node->visible_components_mask) {
      /* ID has no components which affects anything visible.
       * No need bother with it to tag or anything. */
      continue;
    }
    uint flags = 0;
    if (!deg::deg_eval_copy_is_expanded(id_node->id_cow)) {
      flags |= ID_RECALC_SYNC_TO_EVAL;
      if (do_time) {
        if (BKE_animdata_from_id(id_node->id_orig) != nullptr) {
          flags |= ID_RECALC_ANIMATION;
        }
      }
    }
    else {
      if (id_node->visible_components_mask == id_node->previously_visible_components_mask) {
        /* The ID was already visible and evaluated, all the subsequent
         * updates and tags are to be done explicitly. */
        continue;
      }
    }
    /* We only tag components which needs an update. Tagging everything is
     * not a good idea because that might reset particles cache (or any
     * other type of cache).
     *
     * TODO(sergey): Need to generalize this somehow. */
    if (id_type == ID_OB) {
      flags |= ID_RECALC_TRANSFORM | ID_RECALC_GEOMETRY;
    }
    /* For non-copy-on-eval datablocks like images, there is no need to update when
     * they just got added to the depsgraph and there is no flag indicating
     * a specific change that was made to them. Unlike evaluated datablocks which
     * have just been copied.
     * This helps preserve cached image draw data for the compositor. */
    if (ID_TYPE_USE_COPY_ON_EVAL(id_type) || flags != 0) {
      graph_id_tag_update(bmain, graph, id_node->id_orig, flags, DEG_UPDATE_SOURCE_VISIBILITY);
    }
    if (id_type == ID_SCE) {
      /* Make sure collection properties are up to date. */
      id_node->tag_update(graph, DEG_UPDATE_SOURCE_VISIBILITY);
    }
    /* Now when ID is updated to the new visibility state, prevent it from
     * being re-tagged again. Simplest way to do so is to pretend that it
     * was already updated by the "previous" dependency graph.
     *
     * NOTE: Even if the on_visible_update() is called from the state when
     * dependency graph is tagged for relations update, it will be fine:
     * since dependency graph builder re-schedules entry tags, all the
     * tags we request from here will be applied in the updated state of
     * dependency graph. */
    id_node->previously_visible_components_mask = id_node->visible_components_mask;
  }

  /* MIXAR sparse evaluation begin */
  if (work.check_appended >= 0) {
    /* On a directly visible DAG all component bits already have their maximum value.
     * The builder's reverse traversal closes AFFECTS_VISIBILITY, and NOOP pruning only
     * removes edges. For an append check every restored incoming dependency. Retained
     * operations only lose edges, and no new operation has a retained consumer. */
    work.direct_dag &= direct && work.check_appended <= graph->operations.size();
    if (work.direct_dag && work.check_appended) {
      for (const OperationNode *op : graph->operations.as_span().take_back(work.check_appended)) {
        if (!(op->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY)) {
          continue;
        }
        for (const Relation *rel : op->inlinks) {
          if (rel->from->type == NodeType::OPERATION &&
              !(static_cast<const OperationNode *>(rel->from)->flag & DEPSOP_FLAG_AFFECTS_VISIBILITY))
          {
            work.direct_dag = false;
          }
        }
      }
    }
    work.visibility_stable = work.direct_dag;
    work.check_appended = -1;
  }
  /* MIXAR sparse evaluation end */
  graph->need_tag_id_on_graph_visibility_update = false;
  graph->need_tag_id_on_graph_visibility_time_update = false;
}

NodeType geometry_tag_to_component(const ID *id)
{
  const ID_Type id_type = GS(id->name);
  switch (id_type) {
    case ID_OB: {
      const Object *object = id_cast<Object *>(const_cast<ID *>(id));
      switch (object->type) {
        /* Empties don't contain original geometry, but can have evaluated geometry if there are
         * modifiers. */
        case OB_EMPTY: {
          if (!BLI_listbase_is_empty(&object->modifiers)) {
            return NodeType::GEOMETRY;
          }
          break;
        }
        case OB_MESH:
        case OB_CURVES_LEGACY:
        case OB_SURF:
        case OB_FONT:
        case OB_LATTICE:
        case OB_MBALL:
        case OB_CURVES:
        case OB_POINTCLOUD:
        case OB_VOLUME:
        case OB_GREASE_PENCIL:
          return NodeType::GEOMETRY;
        case OB_ARMATURE:
          return NodeType::EVAL_POSE;
          /* TODO(sergey): More cases here? */
        default:
          break;
      }
      break;
    }
    case ID_ME:
    case ID_CU_LEGACY:
    case ID_LT:
    case ID_MB:
    case ID_CV:
    case ID_PT:
    case ID_VO:
    case ID_GR:
      return NodeType::GEOMETRY;
    case ID_PA: /* Particles */
      return NodeType::UNDEFINED;
    case ID_LP:
      return NodeType::PARAMETERS;
    case ID_GD_LEGACY:
      return NodeType::GEOMETRY;
    case ID_PAL: /* Palettes */
      return NodeType::PARAMETERS;
    case ID_MSK:
      return NodeType::PARAMETERS;
    case ID_GP:
      return NodeType::GEOMETRY;
    default:
      break;
  }
  return NodeType::UNDEFINED;
}

void id_tag_update(Main *bmain, ID *id, uint flags, eUpdateSource update_source)
{
  graph_id_tag_update(bmain, nullptr, id, flags, update_source);
  for (deg::Depsgraph *depsgraph : deg::get_all_registered_graphs(bmain)) {
    graph_id_tag_update(bmain, depsgraph, id, flags, update_source);
  }

  if (update_source & DEG_UPDATE_SOURCE_USER_EDIT) {
    BKE_lib_override_id_tag_on_deg_tag_from_user(id);
  }

  /* Accumulate all tags for an ID between two undo steps, so they can be
   * replayed for undo. */
  id->recalc_after_undo_push |= deg_recalc_flags_effective(nullptr, flags);
}

/* IDs that are not covered by the copy-on-evaluation system track updates by storing a runtime
 * update count that gets updated every time the ID is tagged for update. The updated value is the
 * value of a global atomic that is initially zero and gets incremented every time *any* ID of the
 * same type gets updated.
 *
 * The update counts can be used to check if the ID was changed since the last time it was cached
 * by comparing its current update count with the one stored at the moment the ID was cached.
 *
 * A global atomic is used as opposed to incrementing the update count per ID to protect against
 * the case where the ID is destroyed and a new one is created taking its same pointer location,
 * which could be perceived as no update even though the ID was recreated entirely.
 *
 * Only Image IDs are considered for now, but other IDs could be supported if needed. */
static void set_id_update_count(ID *id)
{
  if (GS(id->name) == ID_IM) {
    Image *image = reinterpret_cast<Image *>(id);
    static std::atomic<uint64_t> global_image_update_count = 0;
    image->runtime->update_count = global_image_update_count.fetch_add(1) + 1;
  }
}

void graph_id_tag_update(
    Main *bmain, Depsgraph *graph, ID *id, uint flags, eUpdateSource update_source)
{
  /* Also cover rejected/reentrant tags and edits with no scheduled operation. */
  ++draw_retain::mutation;
  const int debug_flags = (graph != nullptr) ?
                              DEG_debug_flags_get(
                                  reinterpret_cast<::blender::Depsgraph *>(graph)) :
                              G.debug;
  if (graph != nullptr && graph->is_evaluating) {
    /* MIXAR sparse evaluation begin. A broadcast may already have tagged the original. */
    graph->time_source->work.external_recalc.store(true, std::memory_order_relaxed);
    /* MIXAR sparse evaluation end */
    if (debug_flags & G_DEBUG_DEPSGRAPH_TAG) {
      printf("ID tagged for update during dependency graph evaluation.\n");
    }
    return;
  }
  if (debug_flags & G_DEBUG_DEPSGRAPH_TAG) {
    printf("%s: id=%s flags=%s source=%s\n",
           __func__,
           id->name,
           stringify_update_bitfield(flags).c_str(),
           update_source_as_string(update_source));
  }

  set_id_update_count(id);

  IDNode *id_node = (graph != nullptr) ? graph->find_id_node(id) : nullptr;
  if (graph != nullptr) {
    DEG_graph_id_type_tag(reinterpret_cast<::blender::Depsgraph *>(graph), GS(id->name));
  }
  if (flags == 0) {
    deg_graph_node_tag_zero(bmain, graph, id_node, update_source);
  }
  /* Store original flag in the ID.
   * Allows to have more granularity than a node-factory based flags. */
  if (id_node != nullptr) {
    /* MIXAR sparse evaluation begin. Some direct tags have no operation to flush. */
    if (graph->time_source) {
      graph->time_source->work.touch(id_node);
      if (graph->scene && id == &graph->scene->id) {
        note_base_changes(graph, flags, update_source);
      }
    }
    /* MIXAR sparse evaluation end */
    id_node->id_cow->recalc |= flags;
    if (!(id->tag & ID_TAG_RUNTIME) && (id_node->id_cow->recalc & ID_RECALC_ALL)) {
      graph->document_updated = true;
    }
  }
  /* When ID is tagged for update based on an user edits store the recalc flags in the original ID.
   * This way IDs in the undo steps will have this flag preserved, making it possible to restore
   * all needed tags when new dependency graph is created on redo.
   * This is the only way to ensure modifications to animation data (such as keyframes i.e.)
   * properly triggers animation update for the newly constructed dependency graph on redo (while
   * usually newly created dependency graph skips animation update to avoid loss of unkeyed
   * changes). */
  if (update_source == DEG_UPDATE_SOURCE_USER_EDIT) {
    id->recalc |= deg_recalc_flags_effective(graph, flags);
  }
  uint current_flag = flags;
  while (current_flag != 0) {
    IDRecalcFlag tag = IDRecalcFlag(1 << bitscan_forward_clear_uint(&current_flag));
    graph_id_tag_update_single_flag(bmain, graph, id, id_node, tag, update_source);
  }
  /* Special case for nested node tree data-blocks. */
  id_tag_update_ntree_special(bmain, graph, id, flags, update_source);
  /* Direct update tags means that something outside of simulated/cached
   * physics did change and that cache is to be invalidated.
   * This is only needed if data changes. If it's just a drawing, we keep the
   * point cache. */
  if (update_source == DEG_UPDATE_SOURCE_USER_EDIT && flags != ID_RECALC_SHADING) {
    graph_id_tag_update_single_flag(
        bmain, graph, id, id_node, ID_RECALC_POINT_CACHE, update_source);
  }
  deg_graph_tag_parameters_if_needed(bmain, graph, id, id_node, flags, update_source);
}
