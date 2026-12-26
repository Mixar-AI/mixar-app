/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdint>

namespace blender::graph_stats {
/* Exclude unrelated work in render threads from synchronous operator measurements. */
inline thread_local uint64_t evaluations = 0, relation_passes = 0;
}  // namespace blender::graph_stats
