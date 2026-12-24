/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Run the real ownership transfer with guarded-allocated DNA lists. Stand in
 * only for the surrounding ID lifecycle and graph, as in the scheduler fixture. */
struct ViewLayerRuntime {
  int sentinel = 0;
};

namespace deg {
struct IDNode {
  ID *id_cow;
};
struct TestTime {
  struct {
    ViewLayer *evaluated;
  } layer;
};
struct Depsgraph {
  Scene *scene, *scene_cow;
  TestTime *time_source;
};
namespace sparse {
void refresh_scene(Depsgraph *, const IDNode *);
}
struct RuntimeBackup {
  explicit RuntimeBackup(Depsgraph *) {}
  void init_from_id(ID *) {}
  void restore_to_id(ID *) {}
};
void deg_free_eval_copy_datablock(ID *id)
{
  auto *scene = reinterpret_cast<Scene *>(id);
  for (ViewLayer &layer : scene->view_layers) {
    if (!layer.object_bases.is_empty() || layer.basact || layer.runtime->sentinel) {
      abort();
    }
    MEM_delete(layer.runtime);
  }
  scene->view_layers.free_no_destruct();
}
void deg_expand_eval_copy_datablock(Depsgraph *graph, const IDNode *, const Scene *input)
{
  if (input == graph->scene || graph->scene->view_layers.first()->object_bases.is_empty()) {
    abort();
  }
  Scene &copy = *graph->scene_cow;
  copy.customdata_mask = input->customdata_mask;
  copy.customdata_mask_modal = input->customdata_mask_modal;
  BLI_duplicatelist(&copy.view_layers, &input->view_layers);
  for (ViewLayer &layer : copy.view_layers) {
    if (layer.basact || !layer.object_bases.is_empty()) {
      abort();
    }
    layer.runtime = MEM_new<ViewLayerRuntime>(__func__);
  }
}
#include "sparse_scene_copy.inc"

bool transfer_test()
{
  Scene source{}, copy{};
  Base original{}, evaluated{};
  for (int i = 0; i < 2; ++i) {
    auto *layer = MEM_new<ViewLayer>(__func__);
    BLI_addtail(&source.view_layers, layer);
    layer->object_bases = {&original, &original};
    layer->basact = &original;
  }
  auto *old = MEM_new<ViewLayer>(__func__);
  BLI_addtail(&copy.view_layers, old);
  old->object_bases = {&evaluated, &evaluated};
  old->basact = &evaluated;
  old->runtime = MEM_new<ViewLayerRuntime>(__func__);
  old->runtime->sentinel = 7;
  TestTime time{{old}};
  Depsgraph graph{&source, &copy, &time};
  IDNode id{&copy.id};
  source.customdata_mask.vmask = CD_MASK_ORCO;
  source.customdata_mask_modal.lmask = 23;
  sparse::refresh_scene(&graph, &id);
  ViewLayer *fresh = copy.view_layers.first();
  const bool ok = fresh == time.layer.evaluated && fresh->runtime->sentinel == 7 &&
                  fresh->object_bases.first() == &evaluated && fresh->next &&
                  fresh->next->object_bases.is_empty() &&
                  source.view_layers.last()->basact == &original &&
                  source.view_layers.first()->object_bases.first() == &original &&
                  copy.customdata_mask.vmask == CD_MASK_ORCO &&
                  copy.customdata_mask_modal.lmask == 23;
  for (ViewLayer &layer : copy.view_layers) {
    MEM_delete(layer.runtime);
  }
  source.view_layers.free_no_destruct();
  copy.view_layers.free_no_destruct();
  return ok;
}
}  // namespace deg
