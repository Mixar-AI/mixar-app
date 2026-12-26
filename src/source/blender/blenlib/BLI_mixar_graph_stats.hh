/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdint>

namespace blender::graph_stats {
/* A replay selects its viewport by identity. The key is never dereferenced. */
inline thread_local const void *viewport = nullptr;
template<class Graph> bool watches(const Graph &graph)
{
  return (!viewport || viewport == &graph) && graph.is_active && !graph.is_render_pipeline_depsgraph;
}
inline thread_local uint64_t evaluations = 0, relation_passes = 0;
inline thread_local uint64_t builds = 0;
inline thread_local const char *last_refusal = "";
inline void full(const char *reason)
{
  ++builds;
  last_refusal = reason;
}
}  // namespace blender::graph_stats
