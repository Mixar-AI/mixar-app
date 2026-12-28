/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstddef>
#include <cstdint>
#include <unordered_map>
#include <vector>

namespace blender {
struct Base;
struct ViewLayer;
struct ViewLayerRuntime;
struct ID;

namespace deg {
struct OperationNode;
struct Relation;
struct IDNode;
struct Depsgraph;

namespace sparse {

/* The visible-ID pass projects the live nodes in builder order. A set scene, an
 * indirect dependency or a filtered base can disrupt that order. A failed prediction
 * costs the ordinary lookup. Never follow an ID node from a previous topology. */
struct Binding {
  const ID *original;
  ID *evaluated;
  IDNode *node;
};

struct Layer {
  std::vector<Binding> objects;
  std::vector<Base *> changes;
  std::vector<Relation *> always;
  std::vector<Relation *> edges;
  OperationNode *source = nullptr;
  Base *active = nullptr;
  std::vector<Base *> targets;
  ViewLayer *original = nullptr;
  ViewLayer *evaluated = nullptr;
  ViewLayerRuntime *runtime = nullptr;
  uint64_t generation = 0;
  ViewLayerRuntime *evaluated_runtime = nullptr;
  uint64_t evaluated_generation = 0;
  unsigned int tags = 0;
  unsigned int input_tags = 0;
  bool unknown = false;
  bool selection_only = true;
  bool transform_restore = false;
  bool complete_restore = false;
  bool patch = false;
  bool reader = false;
  bool reader_filtered = false;
  /* Clean reader candidates and the flush flags deferred at their hierarchy edge. */
  std::unordered_map<IDNode *, int> deferred_shading;
  bool bound = false;
  bool remapped = false;
  bool reference = false;
  std::size_t hits = 0;
  bool inplace = false;
  bool filtered = false;

  void topology_changed()
  {
    patch = bound;
    source = nullptr;
    bound = remapped = false;
    unknown = true;
    deferred_shading.clear();
    objects.clear();
    changes.clear();
    always.clear();
    edges.clear();
    filtered = inplace = false;
  }

  void reset_tags()
  {
    tags = 0;
    transform_restore = complete_restore = false;
    unknown = false;
    selection_only = true;
    changes.clear();
  }
};

void refresh_scene(Depsgraph *graph, const IDNode *scene);
void prepare_layer(Depsgraph *graph);
void update_scene(Depsgraph *graph, const IDNode *scene);
}  // namespace sparse
}  // namespace deg
}  // namespace blender
