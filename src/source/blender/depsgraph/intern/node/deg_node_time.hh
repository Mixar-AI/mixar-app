/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#pragma once

#include "intern/node/deg_node.hh"
/* MIXAR sparse evaluation begin */
#include "intern/eval/sparse_work.hh"
#include "intern/eval/sparse_layer.hh"
/* MIXAR sparse evaluation end */

namespace blender::deg {

/* Time Source Node. */
struct TimeSourceNode : public Node {
  bool tagged_for_update = false;

  /* MIXAR sparse evaluation begin. Shares the graph's rebuild and destruction lifetime. */
  sparse::Layer layer;
  sparse::Work<struct OperationNode, struct IDNode> work;
  /* MIXAR sparse evaluation end */

  /* TODO: evaluate() operation needed */

  void tag_update(Depsgraph *graph, eUpdateSource source) override;

  void flush_update_tag(Depsgraph *graph);

  DEG_DEPSNODE_DECLARE;
};

}  // namespace blender::deg
