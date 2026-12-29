/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "sparse_layer.hh"

namespace blender::deg::sparse {

/* During flush, walk the changed inputs. During scheduling, release every dirty
 * consumer, including ones reached via a different parent or retained after a pause. */
inline Span<Relation *> outgoing(TimeSourceNode *time, OperationNode *op)
{
  const auto &layer = time->layer;
  if (op == layer.source && layer.filtered && !time->work.stock_schedule()) {
    return Span<Relation *>(layer.edges.data(), int64_t(layer.edges.size()));
  }
  return op->outlinks;
}

inline void collect_pending_edges(TimeSourceNode *time)
{
  auto &layer = time->layer;
  if (!layer.filtered || time->work.stock_schedule()) {
    return;
  }
  layer.edges.clear();
  for (OperationNode *op : time->work.dirty) {
    for (Relation *rel : op->inlinks) {
      if (rel->from == layer.source) {
        layer.edges.push_back(rel);
      }
    }
  }
}
}  // namespace blender::deg::sparse
