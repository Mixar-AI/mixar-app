/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch.hh"

#include "BLI_task.hh"
#include "BLI_task_c.hh"
#include "DNA_anim_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "graph_patch_passes.hh"
#include "intern/eval/deg_eval_copy_on_write.h"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg::patch {
namespace {

/* A row is clean only if every evaluated link is null or points to the
 * expanded evaluated copy of the corresponding captured input. Workers
 * compare addresses before following any link. Never read an original,
 * including a non-COW alias or an ID left dangling by the reader.
 *
 * difference() transfers this result only across equal data, parent and
 * ordered slots. Capture must visit all these targets. A target rebuilt
 * under the same identity keeps its expanded copy. Replaced owners always
 * go through the main-thread check, as do unexpected links and layouts. */
bool clean_links(const Snapshot &old, const Row &row, ID &copy)
{
  const Shape &shape = row.shape;
  if (!shape.variable() || !ELEM(shape.kind, Kind::Object, Kind::Mesh) || copy.override_library ||
      has_links(copy.properties) || has_links(copy.system_properties))
    return false;
  auto materials = [&](const auto &owner) {
    if (owner.totcol != shape.count)
      return false;
    for (int i = 0; i < shape.count; ++i)
      if (!clean_target(old, owner.mat[i], old.slots[shape.first + i]))
        return false;
    return true;
  };
  /* BKE_animdata_foreach_id follows these four sources. */
  auto empty = [](const AnimData *adt) {
    return !adt ||
           (!adt->action && !adt->tmpact && adt->drivers.is_empty() && adt->nla_tracks.is_empty());
  };
  if (shape.kind == Kind::Mesh) {
    const Mesh &mesh = reinterpret_cast<Mesh &>(copy);
    return empty(mesh.adt) && !mesh.key && !mesh.texcomesh && materials(mesh);
  }
  const Object &ob = reinterpret_cast<Object &>(copy);
  return ob.type == OB_MESH && empty(ob.adt) && !ob.track && !ob.instance_collection && !ob.pd &&
         !ob.pose && !ob.rigidbody_constraint && ob.modifiers.is_empty() &&
         ob.greasepencil_modifiers.is_empty() && ob.constraints.is_empty() &&
         ob.shader_fx.is_empty() && ob.particlesystem.is_empty() && !ob.soft &&
         !ob.light_linking && clean_target(old, ob.data, shape.data) &&
         clean_target(old, ob.parent, shape.parent) && materials(ob);
}

CopyState audit(const Snapshot &old, const Row &row)
{
  const IDNode &node = *row.node;
  ID *cow = node.id_cow;
  if (!deg_eval_copy_is_needed(node.id_type) && cow == node.id_orig)
    return CopyState::Inspect;
  if (!cow || cow == node.id_orig)
    return CopyState::Invalid;
  if (!deg_eval_copy_is_expanded(cow))
    return cow->orig_id ? CopyState::Invalid : CopyState::Unexpanded;
  if (cow->orig_id != node.id_orig)
    return CopyState::Invalid;
  return clean_links(old, row, *cow) ? CopyState::Clean : CopyState::Expanded;
}

struct Batch {
  Snapshot *old;
  IndexRange range;
  double deadline;
  void run() const
  {
    for (int i : range) {
      if (!(i & 255) && deadline && BLI_time_now_seconds() >= deadline)
        return;
      Row &row = old->rows[i];
      row.copy = audit(*old, row);
    }
  }
};

}  // namespace

const char *capture_with_audit(Depsgraph &graph, Snapshot &s)
{
  Snapshot &old = *graph.patch_snapshot;
  /* The caller alone runs Blender's builders. The audit writes a separate
   * byte per old row. Capture reads only encounter hints from that buffer.
   * Join even on refusal, before a full build may release any storage. */
  constexpr int grain = 1024;
  if (old.rows.size() <= grain) {
    Batch{&old, old.rows.index_range(), s.deadline}.run();
    return capture(graph, s);
  }
  Vector<Batch> jobs;
  for (int64_t i = 0; i < old.rows.size(); i += grain)
    jobs.append({&old, old.rows.index_range().drop_front(i).take_front(grain), s.deadline});
  TaskPool *pool = BLI_task_pool_create(nullptr, TASK_PRIORITY_HIGH);
  for (Batch &job : jobs)
    BLI_task_pool_push(
        pool,
        [](TaskPool *, void *data) { static_cast<Batch *>(data)->run(); },
        &job,
        false,
        nullptr);
  const char *error = capture(graph, s);
  const double start = BLI_time_now_seconds();
  BLI_task_pool_work_and_wait(pool);
  BLI_task_pool_free(pool);
  s.audit_wait_ms = (BLI_time_now_seconds() - start) * 1000;
  return s.expired() ? "budget" : error;
}

/* Every operation still participates. Sparse work lists may not include
 * pending direct edits or flags left by an interrupted full evaluation.
 * Preserve order by compacting disjoint blocks, then sliding the runs. */
void reset_operations(Depsgraph &graph, const bool removing)
{
  clear_tags(graph.operations,
             removing,
             DEPSOP_FLAG_RETIRED,
             DEPSOP_FLAG_USER_MODIFIED | DEPSOP_FLAG_DIRECTLY_MODIFIED,
             [](int chunks, auto job) {
               threading::parallel_for(IndexRange(chunks), 1, [&](IndexRange range) {
                 for (int j : range)
                   job(j);
               });
             });
}

/* After removal, each retained graph node belongs to one row. Original
 * names, recalc, callbacks and empty-object caches stay on the main thread. */
void restore_metadata(Snapshot &s)
{
  threading::parallel_for(s.rows.index_range(), 1024, [&](IndexRange range) {
    for (int i : range) {
      const Row &row = s.rows[i];
      if (!row.node)
        continue;
      IDNode &node = *row.node;
      if (row.shape.kind == Kind::Collection && !row.shape.locked)
        node.is_collection_fully_expanded = row.shape.expanded;
      if (!node.is_enabled_on_eval) {
        node.is_enabled_on_eval = true;
        if (node.is_visible_on_build)
          for (ComponentNode *component : node.components.values())
            component->affects_visible_id = true;
      }
      node.previously_visible_components_mask = node.visible_components_mask;
      node.previous_customdata_masks = node.customdata_masks;
      node.previous_eval_flags = node.eval_flags;
      node.id_cow_recalc_backup = 0;
      node.is_cow_explicitly_tagged = false;
      if (node.is_user_modified) {
        node.is_user_modified = false;
        for (ComponentNode *comp : node.components.values())
          comp->is_user_modified = false;
      }
    }
  });
}

}  // namespace blender::deg::patch
