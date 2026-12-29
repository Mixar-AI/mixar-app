/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* A reader always copies the Scene. The layer callback builds the new array in
 * current order. Only its local object branches can be redundant. Collection
 * membership enters BKE_object_eval_eval_base_flags through the synced Base. */
bool reader_base_clean(const Depsgraph &graph, const IDNode &node, Base &old, Base &base)
{
  /* Only filter the Scene edge. Animation, driver and explicit visibility
   * inputs still flush through their own relations. The enabled state can
   * be false at both ends of an otherwise identical callback. */
  if (!old.base_orig ||
      !deg_eval_copy_is_expanded(node.id_cow) || node.id_cow->recalc || node.id_orig->recalc ||
      node.is_cow_explicitly_tagged || base.object->mode != OB_MODE_OBJECT ||
      old.object->mode != OB_MODE_OBJECT || old.object->flag != base.object->flag ||
      old.object->visibility_flag != base.object->visibility_flag ||
      old.object->base_flag != base.flag || base.object->base_flag != base.flag ||
      old.object->base_local_view_bits != base.local_view_bits ||
      base.object->base_local_view_bits != base.local_view_bits ||
      old.object->runtime->local_collections_bits != base.local_collections_bits)
  {
    return false;
  }
  /* The new scene supplies the entire Base. Compare all callback outputs
   * against the retained object, even if the source collection changed. */
  Base test{};
  copy_inputs(test, base);
  test.object = old.object;
  BKE_base_eval_flags(&test);
  const bool enabled = !graph.use_visibility_optimization || (test.flag & BASE_ENABLED_VIEWPORT);
  return test.flag == base.flag && enabled == node.is_enabled_on_eval;
}

bool prepare_reader_bases(Depsgraph *graph, Layer &layer)
{
  if (!deg_eval_copy_is_expanded(&graph->scene_cow->id)) {
    return false;
  }
  ViewLayer *evaluated = graph->scene_cow->view_layers.first();
  ViewLayer *live = graph->view_layer;
  if (!evaluated || !evaluated->runtime || !BKE_view_layer_is_synced(*evaluated) ||
      !STREQ(evaluated->name, live->name) || evaluated->flag != live->flag || !index_edges(graph, layer))
  {
    return false;
  }
  const LayerCollection *root = live->layer_collections.first();
  const LayerCollection *prior = evaluated->layer_collections.first();
  if (bool(root) != bool(prior) || (root && root->flag != prior->flag)) {
    return false;
  }
  /* Removed copies and all base_orig pointers can already be dangling.
   * Use the old object address only as a key until a live expanded copy
   * matches. A graph with rebound callbacks can also relocate survivors. */
  struct Slot {
    Base *base;
    size_t ordinal;
  };
  std::unordered_map<const ID *, Slot> previous;
  previous.reserve(layer.objects.size());
  for (Base &old : evaluated->object_bases) {
    if (!old.base_orig) {
      return false;
    }
    if (old.object && !previous.emplace(reinterpret_cast<ID *>(old.object),
                                         Slot{&old, previous.size() + 1}).second)
    {
      return false;
    }
  }
  const bool no_links = graph->light_linking_cache.empty();
  layer.edges = layer.always;
  Cursor cursor{&layer};
  size_t matched = 0, ordinal = 0, survivors = 0, clean = 0, pending = 0;
  unsigned masks = 0, common = ~0u, originals = 0, copies = 0;
  size_t sync_only = 0, explicit_cow = 0, original_pending = 0, cow_pending = 0;
  for (Base &base : live->object_bases) {
    const ID *id = &base.object->id;
    const Binding *row = cursor.next(id);
    IDNode *node = row ? row->node : graph->find_id_node(id);
    if (!node || !node->has_base) {
      continue; /* scene_setup_view_layers_after_remap removes disabled bases. */
    }
    if (!node->mixar_edge) {
      return false;
    }
    ++matched;
    auto found = previous.find(node->id_cow);
    if (found != previous.end()) {
      if ((!layer.patch && found->second.ordinal <= ordinal) || !found->second.ordinal) {
        return false;
      }
      ++survivors;
      ordinal = found->second.ordinal;
      found->second.ordinal = 0;
      Base &old = *found->second.base;
      if (reader_base_clean(*graph, *node, old, base)) {
        ++clean;
        if (no_links && !old.object->light_linking && !base.object->light_linking &&
            !node->is_user_modified)
        {
          layer.deferred_shading.emplace(node, 0);
        }
        continue;
      }
      if (node->is_cow_explicitly_tagged || node->id_orig->recalc || node->id_cow->recalc) {
        ++pending;
        const unsigned orig = node->id_orig->recalc, cow = node->id_cow->recalc;
        masks |= orig | cow;
        common &= orig | cow;
        originals |= orig;
        copies |= cow;
        sync_only += (orig | cow) == ID_RECALC_SYNC_TO_EVAL;
        explicit_cow += node->is_cow_explicitly_tagged;
        original_pending += orig != 0;
        cow_pending += cow != 0;
      }
    }
    layer.edges.push_back(node->mixar_edge);
  }
  if (matched != layer.objects.size()) {
    return false;
  }
  if (enabled("MIXAR_DEG_EVAL_TRACE")) {
    fprintf(stderr,
            "MIXAR_DEG_EVAL reader_bases=%zu retained=%zu clean=%zu added=%zu removed=%zu "
            "pending=%zu recalc=%u common=%u orig_mask=%u cow_mask=%u sync_only=%zu "
            "explicit_cow=%zu orig_pending=%zu cow_pending=%zu\n",
            matched, survivors, clean, matched - survivors, previous.size() - survivors, pending,
            masks, pending ? common : 0u, originals, copies, sync_only, explicit_cow,
            original_pending, cow_pending);
  }
  return true;
}
