/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Shadow the stock traversal before the first live flush write. No worklists,
 * base projections, editor callbacks or changes to graph scratch flags. */
void stock_flush_plan(Depsgraph *graph)
{
  auto &work = graph->time_source->work;
  auto &flags = work.stock;
  flags.clear();
  work.inert.clear();
  for (OperationNode *op : graph->operations) {
    if (op->flag & DEPSOP_FLAG_NEEDS_UPDATE) {
      flags[op] = op->flag;
    }
  }
  std::unordered_set<ComponentNode *> done, pose;
  std::unordered_set<OperationNode *> seen;
  FlushQueue queue;
  for (OperationNode *op : graph->entry_tags) {
    queue.push_back(op);
    seen.insert(op);
  }
  auto mark = [&](OperationNode *op) { flags[op] |= op->flag | DEPSOP_FLAG_NEEDS_UPDATE; };
  while (!queue.empty()) {
    OperationNode *op = queue.front();
    queue.pop_front();
    while (op) {
      mark(op);
      ComponentNode *c = op->owner;
      if (done.insert(c).second) {
        if (!ELEM(c->type, NodeType::PARTICLE_SETTINGS, NodeType::PARTICLE_SYSTEM)) {
          for (OperationNode *member : c->operations) {
            if (c->type != NodeType::GEOMETRY || member->opcode != OperationCode::VISIBILITY) {
              mark(member);
            }
          }
        }
        if (c->type == NodeType::BONE) {
          ComponentNode *parent = c->owner->find_component(NodeType::EVAL_POSE);
          if (!done.contains(parent) && pose.insert(parent).second) {
            queue.push_front(parent->get_entry_operation());
          }
        }
      }
      OperationNode *next = nullptr;
      for (Relation *edge : op->outlinks) {
        if ((edge->flag & RELATION_FLAG_NO_FLUSH) ||
            ((edge->flag & RELATION_FLAG_FLUSH_USER_EDIT_ONLY) &&
             !(flags.at(op) & DEPSOP_FLAG_USER_MODIFIED)))
        {
          continue;
        }
        auto *child = static_cast<OperationNode *>(edge->to);
        flags[child] |= flags.at(op) & DEPSOP_FLAG_FLUSH;
        if (seen.insert(child).second) {
          if (!next) {
            next = child;
          }
          else {
            queue.push_front(child);
          }
        }
      }
      op = next;
    }
  }
}

/* The only permitted omissions are idempotent layer callbacks. Resolve the
 * correspondence independently of the ordered cursor and the change hints.
 * Test the actual flag kernel on a private Base and check both writeback targets. */
void find_inert_bases(Depsgraph *graph, std::unordered_set<IDNode *> &inert)
{
  std::unordered_map<IDNode *, Base *> originals;
  for (Base &base : graph->view_layer->object_bases) {
    if (IDNode *id = graph->find_id_node(&base.object->id)) {
      originals[id] = &base;
    }
  }
  std::unordered_map<const ID *, IDNode *> evaluated;
  for (auto [id, base] : originals) {
    evaluated[id->id_cow] = id;
  }
  for (Base &old : graph->scene_cow->view_layers.first()->object_bases) {
    /* Removed objects can leave dangling pointers in the old list. Compare
     * addresses only until we find a live node. */
    auto it = evaluated.find(reinterpret_cast<ID *>(old.object));
    if (it == evaluated.end()) {
      continue;
    }
    IDNode *id = it->second;
    const Base &base = *originals.at(id);
    const bool fresh_scene = graph->time_source->layer.reader_filtered;
    if (!id->has_base || !deg_eval_copy_is_expanded(id->id_cow) ||
        (!fresh_scene && (old.flag != base.flag ||
                          old.flag_from_collection != base.flag_from_collection ||
                          old.flag_legacy != base.flag_legacy ||
                          old.local_view_bits != base.local_view_bits ||
                          old.local_collections_bits != base.local_collections_bits)) ||
        old.object->flag != base.object->flag ||
        old.object->visibility_flag != base.object->visibility_flag ||
        old.object->mode == OB_MODE_PARTICLE_EDIT)
    {
      continue;
    }
    Base test{};
    test.flag = base.flag;
    test.flag_from_collection = base.flag_from_collection;
    test.local_view_bits = base.local_view_bits;
    test.local_collections_bits = base.local_collections_bits;
    test.object = old.object;
    BKE_base_eval_flags(&test);
    const bool enabled = !graph->use_visibility_optimization ||
                         (test.flag & BASE_ENABLED_VIEWPORT);
    if (enabled == id->is_enabled_on_eval && test.flag == base.flag &&
        test.flag == old.object->base_flag && test.flag == base.object->base_flag &&
        test.local_view_bits == old.object->base_local_view_bits &&
        test.local_view_bits == base.object->base_local_view_bits &&
        test.local_collections_bits == old.object->runtime->local_collections_bits)
    {
      inert.insert(id);
    }
  }
}

bool verify_flush(Depsgraph *graph)
{
  auto &work = graph->time_source->work;
  std::unordered_set<IDNode *> inert;
  if (graph->time_source->layer.filtered) {
    find_inert_bases(graph, inert);
  }
  for (OperationNode *op : graph->operations) {
    const auto it = work.stock.find(op);
    const bool actual = op->flag & DEPSOP_FLAG_NEEDS_UPDATE;
    const bool expected = it != work.stock.end();
    if (actual == expected && (!actual || !((op->flag ^ it->second) & DEPSOP_FLAG_FLUSH))) {
      continue;
    }
    if (expected && !actual && inert.contains(op->owner->owner) && reader_shading_only(graph, *op)) {
      work.inert.insert(op);
      continue;
    }
    if (expected && inert.contains(op->owner->owner) &&
        ELEM(op->opcode,
             OperationCode::OBJECT_FROM_LAYER_ENTRY,
             OperationCode::OBJECT_FROM_LAYER_EXIT,
             OperationCode::OBJECT_BASE_FLAGS,
             OperationCode::SYNCHRONIZE_TO_ORIGINAL,
             OperationCode::VISIBILITY) &&
        (op->opcode != OperationCode::VISIBILITY || op->owner->type == NodeType::VISIBILITY))
    {
      if (!actual) {
        work.inert.insert(op);
      }
      continue;
    }
    fprintf(stderr,
            "MIXAR_DEG_EVAL stage=flush result=mismatch opcode=%d stock=%d sparse=%d\n",
            int(op->opcode),
            int(expected),
            int(actual));
    return false;
  }
  fprintf(stderr,
          "MIXAR_DEG_EVAL stage=flush result=ok stock=%zu inert=%zu\n",
          work.stock.size(),
          work.inert.size());
  return true;
}
