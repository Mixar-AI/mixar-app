/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BKE_anim_data.hh"
#include "BKE_layer.hh"
#include "BKE_object_types.hh"
#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_genfile.h"
#include "DNA_layer_types.h"
#include "DNA_sdna_types.h"
#include "DNA_sequence_types.h"
#include "intern/depsgraph_registry.hh"
#include "sparse_binding.hh"
#include <unordered_map>
#include <unordered_set>

namespace blender::deg::sparse {

namespace {

#include "sparse_scene_verify.inc"

bool can_bind(Depsgraph *graph)
{
  return graph->is_active && graph->mode == DAG_EVAL_VIEWPORT &&
         !graph->is_render_pipeline_depsgraph && !graph->scene->set && graph->scene_cow &&
         graph->view_layer && graph->view_layer->runtime &&
         BKE_view_layer_is_synced(*graph->view_layer);
}

uint64_t generation(ViewLayer *layer)
{
  return layer->runtime->object_bases_array_mutex.generation.load(std::memory_order_relaxed);
}

/* A custom bone shape can feed another ID's visibility. Keep such branches
 * intact, even when the shape's own flags are unchanged. Check once per topology. */
bool local_base_branch(OperationNode *entry)
{
  OperationNode *seen[5] = {entry};
  int count = 1;
  for (int i = 0; i < count; ++i) {
    for (Relation *edge : seen[i]->outlinks) {
      if (edge->flag & RELATION_FLAG_NO_FLUSH) {
        continue;
      }
      auto *op = static_cast<OperationNode *>(edge->to);
      if (op->owner->owner != entry->owner->owner ||
          !ELEM(op->opcode,
                OperationCode::OBJECT_FROM_LAYER_EXIT,
                OperationCode::OBJECT_BASE_FLAGS,
                OperationCode::VISIBILITY,
                OperationCode::SYNCHRONIZE_TO_ORIGINAL) ||
          (op->opcode == OperationCode::VISIBILITY && op->owner->type != NodeType::VISIBILITY))
      {
        return false;
      }
      if (std::find(seen, seen + count, op) == seen + count) {
        if (count == 5) {
          return false;
        }
        seen[count++] = op;
      }
    }
  }
  return true;
}

/* Only this one producer has a sparse fan-out. Retain every non-base consumer,
 * including final scene evaluation. Refresh after pruning and after a patch. */
bool index_edges(Depsgraph *graph, Layer &layer)
{
  IDNode *scene = graph->find_id_node(&graph->scene->id);
  if (!scene) {
    return false;
  }
  ComponentNode *component = scene->find_component(NodeType::LAYER_COLLECTIONS);
  layer.source = component ? component->find_operation(OperationCode::VIEW_LAYER_EVAL) : nullptr;
  if (!layer.source) {
    return false;
  }
  for (Binding &row : layer.objects) {
    row.node->mixar_edge = nullptr;
  }
  layer.always.clear();
  for (Relation *edge : layer.source->outlinks) {
    auto *to = static_cast<OperationNode *>(edge->to);
    IDNode *id = to->owner->owner;
    if (to->opcode != OperationCode::OBJECT_FROM_LAYER_ENTRY || !id->has_base ||
        id->id_type != ID_OB)
    {
      layer.always.push_back(edge);
      continue;
    }
    if (id->mixar_edge) {
      layer.source = nullptr;
      return false;
    }
    id->mixar_edge = edge;
    if (!local_base_branch(to)) {
      layer.always.push_back(edge);
    }
  }
  return true;
}

bool bind(Depsgraph *graph, Layer &layer)
{
  if (!can_bind(graph) || (!layer.source && !index_edges(graph, layer))) {
    return false;
  }
  layer.original = graph->view_layer;
  layer.runtime = layer.original->runtime;
  layer.generation = generation(layer.original);
  layer.evaluated = graph->scene_cow->view_layers.first();
  if (!layer.evaluated || !layer.evaluated->runtime ||
      !BKE_view_layer_is_synced(*layer.evaluated) ||
      !STREQ(layer.evaluated->name, layer.original->name))
  {
    return false;
  }
  layer.evaluated_runtime = layer.evaluated->runtime;
  layer.evaluated_generation = generation(layer.evaluated);
  if (layer.remapped) {
    return true;
  }
  for (Binding &row : layer.objects) {
    row.node->mixar_base = nullptr;
  }
  Cursor cursor{&layer};
  for (Base &base : layer.evaluated->object_bases) {
    if (!base.base_orig) {
      return false;
    }
    const ID *id = &base.base_orig->object->id;
    const Binding *row = cursor.next(id);
    IDNode *node = row ? row->node : graph->find_id_node(id);
    if (!node || !node->mixar_edge || node->id_cow != reinterpret_cast<ID *>(base.object)) {
      return false;
    }
    node->mixar_base = &base;
  }
  return true;
}

bool evaluated_bindings_valid(Depsgraph *graph, const Layer &layer)
{
  return layer.evaluated && layer.evaluated == graph->scene_cow->view_layers.first() &&
         layer.evaluated->runtime == layer.evaluated_runtime &&
         generation(layer.evaluated) == layer.evaluated_generation &&
         BKE_view_layer_is_synced(*layer.evaluated);
}

bool unchanged_layer(Depsgraph *graph, const Layer &layer)
{
  return layer.bound && layer.original == graph->view_layer &&
         layer.runtime == graph->view_layer->runtime &&
         generation(graph->view_layer) == layer.generation &&
         evaluated_bindings_valid(graph, layer) && layer.original->flag == layer.evaluated->flag &&
         STREQ(layer.original->name, layer.evaluated->name);
}

#include "sparse_layer_diff.inc"

/* Reuse bases on isolated scene edits or a proved transform restore. Paint and edit modes have extra
 * callbacks and may change the active object without an ordinary object pick. */
bool prepare_delta(Depsgraph *graph, Layer &layer)
{
  const uint allowed = ID_RECALC_SELECT | ID_RECALC_BASE_FLAGS | ID_RECALC_SYNC_TO_EVAL |
                       ID_RECALC_PARAMETERS |
                       (layer.complete_restore ? uint(ID_RECALC_TAG_FOR_UNDO | ID_RECALC_EDITORS) : 0u);
  if (!layer.tags || (layer.tags & ~allowed) || (graph->scene_cow->id.recalc & ~allowed) ||
      (graph->scene->adt && (!layer.complete_restore ||
                             BKE_animdata_id_is_animated(&graph->scene->id))))
  {
    return false;
  }
  if (layer.complete_restore) {
    if (layer.unknown || !unchanged_layer(graph, layer)) {
      return false;
    }
    /* Selection and transform tags share a flush with directional tags.
     * Keep every independent entry. Only objects with bases can need an
     * additional edge from this layer. Never follow a stale back-pointer. */
    std::unordered_set<Base *> covered(layer.changes.begin(), layer.changes.end());
    auto include = [&](IDNode *node) {
      Base *base = node->mixar_base;
      if (!node->mixar_edge || !base || !base->base_orig ||
          reinterpret_cast<ID *>(base->object) != node->id_cow ||
          reinterpret_cast<ID *>(base->base_orig->object) != node->id_orig)
      {
        return false;
      }
      if (covered.insert(base->base_orig).second) {
        layer.changes.push_back(base->base_orig);
      }
      return true;
    };
    for (OperationNode *entry : graph->entry_tags) {
      IDNode *node = entry->owner->owner;
      if (node->id_orig != &graph->scene->id && node->id_type == ID_OB && node->has_base &&
          !include(node))
      {
        return false;
      }
    }
    /* Another layer's active graph can have written different flags to
     * the same originals. Keep those callbacks even on an unchanged Base. */
    if (get_all_registered_graphs(graph->bmain).size() != 1 ||
        !graph->scene->view_layers.is_single())
    {
      for (const Binding &row : layer.objects) {
        IDNode *node = row.node;
        Base *old = node->mixar_base;
        if (!old || !old->base_orig || !deg_eval_copy_is_expanded(node->id_cow)) {
          return false;
        }
        Base &base = *old->base_orig;
        if ((!same_inputs(*old, base) || old->object->flag != base.object->flag ||
             base.object->base_flag != base.flag || old->object->base_flag != base.flag ||
             base.object->base_local_view_bits != base.local_view_bits ||
             old->object->base_local_view_bits != base.local_view_bits ||
             old->object->runtime->local_collections_bits != base.local_collections_bits) &&
            !include(node))
        {
          return false;
        }
      }
    }
  }
  else {
    for (OperationNode *entry : graph->entry_tags) {
      ID *owner = entry->owner->owner->id_orig;
      if (owner == &graph->scene->id) {
        continue;
      }
      if (!layer.transform_restore || layer.unknown || !unchanged_layer(graph, layer) ||
          std::none_of(layer.changes.begin(), layer.changes.end(), [&](Base *base) {
            return reinterpret_cast<ID *>(base->object) == owner;
          }))
      {
        return false;
      }
    }
  }
  if (layer.unknown || !unchanged_layer(graph, layer)) {
    /* Unscoped activation must prove the entire base correspondence. The
     * ordinary scene copy still refreshes every layer's non-base data. */
    const bool activation = layer.selection_only &&
                            layer.tags == (ID_RECALC_SELECT | ID_RECALC_SYNC_TO_EVAL);
    const bool implicit = !(layer.tags & ~(ID_RECALC_SELECT | ID_RECALC_BASE_FLAGS)) &&
                          !graph->find_id_node(&graph->scene->id)->is_cow_explicitly_tagged;
    if ((!activation && !implicit) || !diff_layer(graph, layer)) {
      return false;
    }
  }
  if ((layer.original->basact && layer.original->basact->object->mode != OB_MODE_OBJECT) ||
      (layer.evaluated->basact && layer.evaluated->basact->object->mode != OB_MODE_OBJECT))
  {
    return false;
  }
  layer.active = nullptr;
  if (Base *active = layer.original->basact) {
    IDNode *node = graph->find_id_node(&active->object->id);
    if (node && node->has_base) {
      if (!node->mixar_base || node->mixar_base->base_orig != active) {
        return false;
      }
      layer.active = node->mixar_base;
    }
  }
  layer.edges = layer.always;
  for (Base *base : layer.changes) {
    IDNode *node = graph->find_id_node(&base->object->id);
    if (base->object->mode != OB_MODE_OBJECT || !node || !node->mixar_edge || !node->mixar_base ||
        node->mixar_base->base_orig != base)
    {
      return false;
    }
    layer.targets.push_back(node->mixar_base);
    layer.edges.push_back(node->mixar_edge);
  }
  return true;
}

#include "sparse_reader_bases.inc"

/* On a patch the old evaluated scene still owns its bases. Read only those of
 * retained, live nodes. Their original back-pointers may already be dangling.
 * Fresh nodes have no prior binding. Compare every input used by BKE_base_eval_flags
 * and keep fresh, changed, or side-effecting bases on the ordinary evaluation path. */
bool prepare_patch(Depsgraph *graph, Layer &layer)
{
  /* A restore mixed with an unscoped Scene tag still needs the ordinary
   * copy. Filter its local callbacks only after comparing every base. */
  const bool compare = (layer.complete_restore && unchanged_layer(graph, layer) &&
                        (!graph->scene->adt || !BKE_animdata_id_is_animated(&graph->scene->id)));
  if (graph->has_animated_visibility || !deg_eval_copy_is_expanded(&graph->scene_cow->id) ||
      (!compare && (!layer.patch || layer.original != graph->view_layer ||
                    layer.runtime != graph->view_layer->runtime ||
                    !evaluated_bindings_valid(graph, layer) ||
                    !(layer.tags & ID_RECALC_HIERARCHY))) ||
      !index_edges(graph, layer))
  {
    return false;
  }
  /* A complete in-place restore keeps every original base address. */
  Base *prior = nullptr;
  if (compare) {
    ViewLayer *evaluated = graph->scene_cow->view_layers.first();
    if (!evaluated || !evaluated->runtime || !BKE_view_layer_is_synced(*evaluated) ||
        !STREQ(evaluated->name, graph->view_layer->name))
    {
      return false;
    }
    prior = evaluated->object_bases.first();
  }
  layer.edges = layer.always;
  Cursor cursor{&layer};
  for (Base &base : graph->view_layer->object_bases) {
    const ID *id = &base.object->id;
    const Binding *row = cursor.next(id);
    IDNode *node = row ? row->node : graph->find_id_node(id);
    if (!node || !node->has_base || !node->mixar_edge) {
      return false;
    }
    Base *old = node->mixar_base;
    if (compare) {
      if (!prior || prior->base_orig != &base) {
        return false;
      }
      /* A new evaluated object must run its base callbacks. */
      old = reinterpret_cast<ID *>(prior->object) == node->id_cow ? prior : nullptr;
      prior = prior->next;
    }
    if (!old || !same_inputs(*old, base) || node->id_cow != reinterpret_cast<ID *>(old->object) ||
        !node->is_enabled_on_eval || !deg_eval_copy_is_expanded(node->id_cow) ||
        node->id_cow->recalc || old->object->base_flag != base.flag ||
        base.object->base_flag != base.flag ||
        base.object->base_local_view_bits != base.local_view_bits ||
        old->object->base_local_view_bits != base.local_view_bits ||
        old->object->runtime->local_collections_bits != base.local_collections_bits ||
        old->object->visibility_flag != base.object->visibility_flag ||
        old->object->flag != base.object->flag || old->object->mode != OB_MODE_OBJECT)
    {
      layer.edges.push_back(node->mixar_edge);
    }
  }
  return !prior;
}

}  // namespace

void prepare_layer(Depsgraph *graph)
{
  auto &layer = graph->time_source->layer;
  auto &work = graph->time_source->work;
  layer.deferred_shading.clear();
  layer.input_tags = layer.tags;
  layer.targets.clear();
  layer.inplace = layer.filtered = false;
  const bool single = layer.tags && get_all_registered_graphs(graph->bmain).size() == 1;
  if (!work.full && layer.reader && can_bind(graph)) {
    layer.filtered = prepare_reader_bases(graph, layer);
  }
  else if (!work.full && layer.tags && (layer.bound || layer.patch) && can_bind(graph) &&
           (single || layer.complete_restore))
  {
    layer.inplace = prepare_delta(graph, layer);
    layer.filtered = layer.inplace || prepare_patch(graph, layer);
  }
  if (!layer.filtered) {
    layer.deferred_shading.clear();
  }
  if (layer.filtered && !layer.objects.empty()) {
    /* The stock fan-out sets the type bit even for an active-only change with no
     * object recalc bits. Keep it for update consumers. */
    DEG_graph_id_type_tag(reinterpret_cast<::blender::Depsgraph *>(graph), ID_OB);
  }
  if ((layer.tags || layer.reader) && enabled("MIXAR_DEG_EVAL_TRACE")) {
    fprintf(stderr,
            "MIXAR_DEG_EVAL layer=%s restore=%d bound=%d unknown=%d entries=%lld "
            "targets=%zu always=%zu inputs=%u recalc=%u single=%d reader=%d clean=%zu\n",
            layer.inplace ? "delta" : layer.filtered ? "patch" : "full",
            int(layer.complete_restore), int(layer.bound), int(layer.unknown),
            static_cast<long long>(graph->entry_tags.size()), layer.targets.size(),
            layer.always.size(), layer.tags,
            graph->scene_cow ? uint(graph->scene_cow->id.recalc) : 0u, int(single),
            int(layer.reader), layer.deferred_shading.size());
  }
  layer.reader_filtered = layer.reader && layer.filtered;
  layer.reader = layer.patch = false;
  if (!layer.inplace) {
    layer.reset_tags();
  }
}

void update_scene(Depsgraph *graph, const IDNode *scene)
{
  auto &work = graph->time_source->work;
  auto &layer = graph->time_source->layer;
  const bool trace = enabled("MIXAR_DEG_EVAL_TRACE");
  const double start = trace ? BLI_time_now_seconds() : 0;
  const bool inplace = layer.inplace && !work.full && !layer.unknown &&
                       layer.targets.size() == layer.changes.size() && can_bind(graph) &&
                       unchanged_layer(graph, layer);
  layer.remapped = false;
  layer.hits = 0;
  bool fallback = layer.inplace && !inplace;
  if (inplace) {
    refresh_scene(graph, scene);
    layer.evaluated->basact = layer.active;
    for (size_t i = 0; i < layer.targets.size(); ++i) {
      copy_inputs(*layer.targets[i], *layer.changes[i]);
    }
  }
  else {
    deg_update_eval_copy_datablock(graph, scene);
  }
  if (work.verify) {
    const SceneSnapshot proposal(*graph->scene_cow, inplace ? "delta" : "remap");
    layer.reference = true;
    deg_update_eval_copy_datablock(graph, scene);
    layer.reference = false;
    const SceneSnapshot reference(*graph->scene_cow, "copy");
    if (!proposal.valid || !reference.valid) {
      /* The failing snapshot already reported its invariant. No comparison was possible. */
      fallback = true;
    }
    else {
      fallback |= !proposal.compare(reference);
      if (!fallback) {
        fprintf(stderr, "MIXAR_DEG_EVAL stage=scene result=ok\n");
      }
    }
  }

  if (trace) {
    fprintf(stderr,
            "MIXAR_DEG_EVAL scene=%s inputs=%u recalc=%u targets=%zu remapped=%zu fused=%d "
            "scene_ms=%.4f\n",
            inplace        ? "delta" :
            layer.filtered ? "patch" :
                             "copy",
            layer.input_tags,
            uint(graph->scene_cow->id.recalc),
            layer.targets.size(),
            layer.hits,
            int(layer.remapped),
            (BLI_time_now_seconds() - start) * 1000);
  }
  layer.reset_tags();
  if (work.verify) {
    layer.remapped = false; /* The reference copy replaced all predicted bindings. */
  }
  if (fallback) {
    /* The stock copy is already installed. Restore the complete layer fan-out before
     * initializing any worker counters. The entry tags have not been consumed yet. */
    layer.bound = layer.filtered = layer.inplace = false;
    work.full = work.clear_all = work.reseed = true;
    deg_graph_flush_updates(graph);
  }
  else if (!inplace || work.verify) {
    layer.bound = !work.full && bind(graph, layer);
  }
}

}  // namespace blender::deg::sparse
