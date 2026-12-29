/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <cstdint>

namespace blender::deg {
struct ComponentNode;
struct Depsgraph;
struct Node;
struct Relation;

namespace patch {

/* Only time inputs and edges internal to one component can be pruned.
 * These relations remain allocated, disconnected from both adjacencies. */
struct PrunedLink {
  Relation *edge;
  int64_t input, output;
};

/* Invert remove_and_reorder in reverse removal order. A time source is
 * shared across components and has no input slots or evaluation callback.
 * Its flush only tags all destinations with DEG_UPDATE_SOURCE_TIME. */
template<class Links, class Edge> void restore_link(Links &links, Edge *edge, int64_t slot)
{
  links.append(edge);
  if (slot >= 0)
    std::swap(links[slot], links.last());
}

void touch_component(Depsgraph &graph, Node *node);
void forget_component(Depsgraph &graph, ComponentNode *component);

}  // namespace patch
}  // namespace blender::deg
