/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"

#include <utility>

#include "BLI_time.hh"
#include "DNA_layer_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "deg_builder_nodes.h"
#include "intern/depsgraph.hh"
#include "intern/depsgraph_relation.hh"
#include "intern/eval/deg_eval_copy_on_write.h"
#include "intern/node/deg_node_operation.hh"
#include "intern/node/deg_node_time.hh"
#include "pipeline_view_layer.h"

namespace blender::deg::patch {
namespace {

/* The reference has independent nodes, callbacks, tags, edges and arena. Existing expanded
 * IDs are borrowed strictly during construction. No evaluation runs on the borrowed copies.
 * In particular the builder must never free an unclaimed evaluated ID owned by the live graph. */
class ReferenceNodes : public DepsgraphNodeBuilder {
  const Depsgraph &live_;

 public:
  ReferenceNodes(Depsgraph &reference, DepsgraphBuilderCache &cache, const Depsgraph &live)
      : DepsgraphNodeBuilder(live.bmain, &reference, &cache), live_(live)
  {
  }

  void begin_build() override
  {
    for (const IDNode *node : live_.id_nodes) {
      IDInfo info{};
      info.id_cow = node->id_cow == node->id_orig || !deg_eval_copy_is_expanded(node->id_cow) ?
                        nullptr :
                        node->id_cow;
      info.previously_visible_components_mask = node->visible_components_mask;
      info.previous_eval_flags = node->eval_flags;
      info.previous_customdata_masks = node->customdata_masks;
      id_info_hash_.add_new(node->id_orig_session_uid, info);
    }
    for (const OperationNode *op : live_.entry_tags) {
      saved_entry_tags_.append_as(op);
    }
    for (const OperationNode *op : live_.operations) {
      if (op->flag & DEPSOP_FLAG_NEEDS_UPDATE) {
        needs_update_operations_.append_as(op);
      }
    }
  }

  ~ReferenceNodes() override
  {
    id_info_hash_.clear();
  }
};

class ReferencePipeline : public ViewLayerBuilderPipeline {
  Depsgraph &live_;

 public:
  ReferencePipeline(Depsgraph &reference, Depsgraph &live)
      : ViewLayerBuilderPipeline(reinterpret_cast<blender::Depsgraph *>(&reference)), live_(live)
  {
  }

  std::unique_ptr<DepsgraphNodeBuilder> construct_node_builder() override
  {
    return std::make_unique<ReferenceNodes>(*deg_graph_, builder_cache_, live_);
  }
};

using Mapping = Map<const Node *, const Node *>;

/* Run the real scene copy, remap and disabled-base filter on scratch storage. Newly allocated
 * object COW shells may not have orig_id yet, so compare the actual remapped pointers. */
bool bases(Depsgraph &g, const Snapshot &s)
{
  IDNode scratch{};
  scratch.init(&g.scene->id, "");
  scratch.linked_state = DEG_ID_LINKED_DIRECTLY;
  scratch.init_copy_on_write();
  Scene *evaluated = reinterpret_cast<Scene *>(deg_update_eval_copy_datablock(&g, &scratch));
  ViewLayer *layer = evaluated->view_layers.first();
  if (!layer || !STREQ(layer->name, g.view_layer->name)) {
    return false;
  }
  const Span<Base *> array = layer->object_bases_array();
  if (array.size() != s.bases.size()) {
    return false;
  }
  for (int i : array.index_range()) {
    const IDNode *expected = g.find_id_node(s.bases[i]);
    if (!expected || array[i]->object != reinterpret_cast<Object *>(expected->id_cow) ||
        !array[i]->base_orig || &array[i]->base_orig->object->id != s.bases[i])
    {
      return false;
    }
  }
  return true;
}

const char *compare_graphs(
    Depsgraph &g, Depsgraph &ref, const Snapshot &s, Span<int> recalc, ID *&bad)
{
  if (!same_physics(g, ref))
    return "physics_cache";
  if (!g.light_linking_cache.matches(ref.light_linking_cache))
    return "light_linking";
  if (g.id_nodes.size() != ref.id_nodes.size() || g.operations.size() != ref.operations.size() ||
      g.id_hash.size() != ref.id_hash.size() || g.entry_tags.size() != ref.entry_tags.size() ||
      g.has_animated_visibility != ref.has_animated_visibility ||
      g.need_update_nodes_visibility != ref.need_update_nodes_visibility ||
      g.need_tag_id_on_graph_visibility_update != ref.need_tag_id_on_graph_visibility_update ||
      g.need_tag_id_on_graph_visibility_time_update !=
          ref.need_tag_id_on_graph_visibility_time_update ||
      memcmp(g.id_type_updated, ref.id_type_updated, sizeof(g.id_type_updated)) ||
      memcmp(g.id_type_exist, ref.id_type_exist, sizeof(g.id_type_exist)) ||
      g.time_source->tagged_for_update != ref.time_source->tagged_for_update)
  {
    return "graph";
  }
  for (const Row &row : s.rows) {
    if (row.base >= 0 &&
        (row.old_base != row.base || !row.flags || row.flags->owner->owner != row.node ||
         row.flags->opcode != OperationCode::OBJECT_BASE_FLAGS || s.bases[row.base] != row.id))
    {
      bad = row.id;
      return "base_binding";
    }
  }
  Mapping mapping;
  mapping.reserve(g.operations.size() + 1);
  mapping.add_new(g.time_source, ref.time_source);
  for (int i : g.id_nodes.index_range()) {
    IDNode *a = g.id_nodes[i], *b = ref.id_nodes[i];
    bad = b->id_orig;
    if (a->id_orig != b->id_orig || a->id_orig_session_uid != b->id_orig_session_uid ||
        a->id_type != b->id_type || a->name != b->name || a->linked_state != b->linked_state ||
        a->components.size() != b->components.size() || g.find_id_node(a->id_orig) != a ||
        a->has_base != b->has_base ||
        a->is_collection_fully_expanded != b->is_collection_fully_expanded)
    {
      return "id";
    }
    /* Expanded copies are borrowed by the reference, including replaced
     * owners. Equal flags alone would miss a discarded evaluated copy. */
    if (b->id_cow != b->id_orig && deg_eval_copy_is_expanded(b->id_cow) && a->id_cow != b->id_cow)
      return "evaluated_copy";
    if (a->id_cow->recalc != recalc[i] ||
        a->is_cow_explicitly_tagged != b->is_cow_explicitly_tagged ||
        a->id_cow_recalc_backup != b->id_cow_recalc_backup ||
        a->is_user_modified != b->is_user_modified)
    {
      return "recalc";
    }
    if (a->is_visible_on_build != b->is_visible_on_build ||
        a->is_enabled_on_eval != b->is_enabled_on_eval ||
        a->visible_components_mask != b->visible_components_mask ||
        a->previously_visible_components_mask != b->previously_visible_components_mask ||
        a->eval_flags != b->eval_flags || a->previous_eval_flags != b->previous_eval_flags ||
        a->customdata_masks != b->customdata_masks ||
        a->previous_customdata_masks != b->previous_customdata_masks)
    {
      return "visibility_or_mask";
    }
    for (ComponentNode *ca : a->components.values()) {
      ComponentNode *cb = b->find_component(ca->type, ca->name);
      if (!cb || ca->owner != a || ca->operations.size() != cb->operations.size() ||
          ca->affects_visible_id != cb->affects_visible_id ||
          ca->possibly_affects_visible_id != cb->possibly_affects_visible_id ||
          ca->is_user_modified != cb->is_user_modified)
      {
        return "component";
      }
      for (OperationNode *op : ca->operations) {
        OperationNode *other = cb->find_operation(op->opcode, op->name, op->name_tag);
        if (!other || op->owner != ca || op->is_noop() != other->is_noop() ||
            op->flag != other->flag ||
            g.entry_tags.contains(op) != ref.entry_tags.contains(other) ||
            (ca->get_entry_operation() == op) != (cb->get_entry_operation() == other) ||
            (ca->get_exit_operation() == op) != (cb->get_exit_operation() == other) ||
            !mapping.add(op, other))
        {
          fprintf(stderr,
                  "MIXAR_GRAPH operation=%s flags=%d expected_flags=%d entry=%d "
                  "expected_entry=%d\n",
                  operationCodeAsString(op->opcode),
                  op->flag,
                  other ? other->flag : -1,
                  int(g.entry_tags.contains(op)),
                  int(other && ref.entry_tags.contains(other)));
          return "operation";
        }
        if (!same_callback(*op, *other, g, ref, s.rows[i].base))
          return "callback";
      }
    }
  }
  bad = nullptr;
  Set<const Node *> seen;
  for (OperationNode *op : g.operations) {
    if (!mapping.contains(op) || !seen.add(op)) {
      return "operation_index";
    }
  }
  if (mapping.size() != seen.size() + 1) {
    return "operation_count";
  }
  if (const char *error = compare_adjacency(g, ref, s, mapping, bad))
    return error;
  if (!bases(ref, s) || !bases(g, s)) {
    return "evaluated_bases";
  }
  return nullptr;
}

void adopt(Depsgraph &g, Depsgraph &ref)
{
  g.clear_all_nodes();
  exchange_physics(g, ref);
  g.build_allocator.transfer_ownership_from(ref.build_allocator);
  g.light_linking_cache = std::move(ref.light_linking_cache);
  g.recycled_relations = std::move(ref.recycled_relations);
  g.patch_pruned = std::move(ref.patch_pruned);
  g.id_hash = std::move(ref.id_hash);
  g.id_nodes = std::move(ref.id_nodes);
  g.operations = std::move(ref.operations);
  g.entry_tags = std::move(ref.entry_tags);
  g.time_source = std::exchange(ref.time_source, nullptr);
  g.scene_cow = ref.scene_cow;
  g.has_animated_visibility = ref.has_animated_visibility;
  g.patch_visibility_cycle = ref.patch_visibility_cycle;
  g.need_update_nodes_visibility = ref.need_update_nodes_visibility;
  g.need_tag_id_on_graph_visibility_update = ref.need_tag_id_on_graph_visibility_update;
  g.need_tag_id_on_graph_visibility_time_update = ref.need_tag_id_on_graph_visibility_time_update;
  memcpy(g.id_type_updated, ref.id_type_updated, sizeof(g.id_type_updated));
  memcpy(g.id_type_exist, ref.id_type_exist, sizeof(g.id_type_exist));
  g.need_update_relations = false;
}

}  // namespace

bool verify(Depsgraph &g, Snapshot &s, const Plan &plan, double &patch_ms)
{
  Depsgraph ref(g.bmain, g.scene, g.view_layer, g.mode);
  ref.is_active = g.is_active;
  ref.need_tag_id_on_graph_visibility_time_update = g.need_tag_id_on_graph_visibility_time_update;
  memcpy(ref.id_type_updated, g.id_type_updated, sizeof(g.id_type_updated));
  memcpy(ref.id_type_exist, g.id_type_exist, sizeof(g.id_type_exist));
  Vector<int> original, expected;
  for (IDNode *node : g.id_nodes) {
    original.append(
        node->id_cow == node->id_orig && !s.find(node->id_orig) ? 0 : node->id_cow->recalc);
  }
  ReferencePipeline(ref, g).build();
  for (IDNode *node : ref.id_nodes) {
    expected.append(node->id_cow->recalc);
  }
  for (int i : g.id_nodes.index_range()) {
    IDNode *node = g.id_nodes[i];
    if (node->id_cow != node->id_orig || s.find(node->id_orig)) {
      node->id_cow->recalc = original[i];
    }
  }
  const double start = BLI_time_now_seconds();
  apply(g, s, plan);
  patch_ms += (BLI_time_now_seconds() - start) * 1000;
  ID *bad = nullptr;
  const char *error = compare_graphs(g, ref, s, expected, bad);
  /* Exactly one graph owns each borrowed evaluated copy on return. */
  for (int i : ref.id_nodes.index_range()) {
    IDNode *node = ref.id_nodes[i];
    IDNode *live = g.find_id_node(node->id_orig);
    if (error) {
      node->id_cow->recalc = expected[i];
    }
    if (live && live->id_cow == node->id_cow) {
      (error ? live : node)->id_cow = nullptr;
    }
  }
  if (error) {
    s.mismatch = error;
    if (bad)
      s.culprit = bad->name;
    adopt(g, ref);
    return false;
  }
  return true;
}

}  // namespace blender::deg::patch
