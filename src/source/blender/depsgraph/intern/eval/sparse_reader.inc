/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* A relations update tags hierarchy independently of VIEW_LAYER_EVAL.
 * Object hierarchy flushes LIGHT_LINKING_UPDATE and thereby the entire
 * shading component. With no linking, that only advances the shading
 * timestamp on an otherwise unchanged object. Keep external consumers,
 * directly tagged components and all ordinary material inputs. */
bool reader_hierarchy_edge(TimeSourceNode &time,
                           const OperationNode &from,
                           const OperationNode &to)
{
  if (from.opcode != OperationCode::HIERARCHY || to.opcode != OperationCode::LIGHT_LINKING_UPDATE ||
      time.work.full || !time.layer.filtered || from.owner->owner != to.owner->owner ||
      to.owner->type != NodeType::SHADING)
  {
    return false;
  }
  auto &candidates = time.layer.deferred_shading;
  const auto it = candidates.find(to.owner->owner);
  if (it == candidates.end()) {
    return false;
  }
  for (const OperationNode *member : to.owner->operations) {
    if ((member->flag & DEPSOP_FLAG_NEEDS_UPDATE) ||
        !ELEM(member->opcode, OperationCode::LIGHT_LINKING_UPDATE, OperationCode::SHADING,
              OperationCode::SHADING_DONE))
    {
      return false;
    }
    for (const Relation *edge : member->outlinks) {
      if (!(edge->flag & RELATION_FLAG_NO_FLUSH) &&
          static_cast<const OperationNode *>(edge->to)->owner != to.owner)
      {
        return false;
      }
    }
  }
  it->second |= from.flag & DEPSOP_FLAG_FLUSH;
  return true;
}

/* A later mesh or material input marks the entire shading component.
 * Replay the deferred hierarchy flags through the ordinary traversal,
 * including the edge to SHADING_DONE. Never tag an inert component. */
void reader_resume_shading(const TimeSourceNode &time, OperationNode *op, FlushQueue *queue)
{
  const auto &candidates = time.layer.deferred_shading;
  const auto it = candidates.find(op->owner->owner);
  if (it != candidates.end() && it->second) {
    op->flag |= it->second;
    if (!op->scheduled) {
      op->scheduled = true;
      queue->push_front(op);
    }
  }
}

/* Independently audit the missing component against the unfiltered plan.
 * Only an object hierarchy edge may have reached it from outside. */
bool reader_shading_only(Depsgraph *graph, const OperationNode &op)
{
  const IDNode *id = op.owner->owner;
  if (op.owner->type != NodeType::SHADING || id->id_type != ID_OB ||
      !graph->light_linking_cache.empty() || id->id_orig->recalc || id->id_cow->recalc ||
      reinterpret_cast<const Object *>(id->id_orig)->light_linking ||
      reinterpret_cast<const Object *>(id->id_cow)->light_linking)
  {
    return false;
  }
  bool hierarchy = false;
  for (const OperationNode *member : op.owner->operations) {
    if (!ELEM(member->opcode, OperationCode::LIGHT_LINKING_UPDATE, OperationCode::SHADING,
              OperationCode::SHADING_DONE) || (member->flag & DEPSOP_FLAG_NEEDS_UPDATE))
    {
      return false;
    }
    for (const Relation *edge : member->inlinks) {
      if (edge->flag & RELATION_FLAG_NO_FLUSH || edge->from->type != NodeType::OPERATION) {
        continue;
      }
      auto *parent = static_cast<OperationNode *>(edge->from);
      if (parent->owner == op.owner || !graph->time_source->work.stock.contains(parent)) {
        continue;
      }
      if (parent->owner->owner != id || parent->opcode != OperationCode::HIERARCHY ||
          member->opcode != OperationCode::LIGHT_LINKING_UPDATE)
      {
        return false;
      }
      hierarchy = true;
    }
  }
  return hierarchy;
}
