/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

constexpr int BASE_ENABLED_VIEWPORT = 2;
/* Model a kernel input that the cheap patch predicate failed to notice. */
void BKE_base_eval_flags(Base *base)
{
  if (base->object->visibility_flag == 77)
    base->flag ^= 1;
}

void sparse::refresh_scene(Depsgraph *g, const IDNode *)
{
  g->scene_cow->r = g->scene->r;
  g->scene_cow->customdata_mask = g->scene->customdata_mask;
  g->scene_cow->customdata_mask_modal = g->scene->customdata_mask_modal;
  g->scene_cow->property = g->scene->property;
}
void deg_update_eval_copy_datablock(Depsgraph *g, const IDNode *)
{
  g->scene_cow->r = g->scene->r;
  g->scene_cow->customdata_mask = g->scene->customdata_mask;
  g->scene_cow->customdata_mask_modal = g->scene->customdata_mask_modal;
  g->scene_cow->property = g->scene->property;
  auto *layer = g->scene_cow->view_layers.first();
  layer->basact = nullptr;
  layer->object_bases.resize(g->view_layer->object_bases.size());
  sparse::Cursor cursor{g->time.layer.reference ? nullptr : &g->time.layer};
  int n = 0;
  for (Base &base : g->view_layer->object_bases) {
    Base &to = layer->object_bases[n++];
    to = base;
    to.base_orig = &base;
    to.next = n == layer->object_bases.size() ? nullptr : &layer->object_bases[n];
    if (&base == g->view_layer->basact)
      layer->basact = &to;
    const auto *row = cursor.next(&base.object->id);
    to.object = static_cast<Object *>(row ? row->evaluated :
                                            g->find_id_node(&base.object->id)->id_cow);
  }
}
struct SceneSnapshot {
  /* The stub has no SDNA. Compare all the synthetic base fields and the active index. */
  std::vector<Base> bases;
  int active = -1;

  static inline bool inject_invalid = false;
  bool valid = true;
  static inline bool inject_difference = false;
  SceneSnapshot(Scene &scene, const char *)
  {
    if (inject_invalid) {
      valid = inject_invalid = false;
      fprintf(stderr, "MIXAR_DEG_EVAL stage=scene result=invalid rule=injected\n");
    }
    auto *layer = scene.view_layers.first();
    bases = layer->object_bases;
    if (layer->basact)
      active = int(layer->basact - layer->object_bases.data());
  }
  bool compare(const SceneSnapshot &other) const
  {
    assert(valid && other.valid);
    bool same = !std::exchange(inject_difference, false) && other.active == active &&
                other.bases.size() == bases.size();
    for (size_t i = 0; same && i < bases.size(); ++i) {
      const Base &a = bases[i], &b = other.bases[i];
      same = a.object == b.object && a.base_orig == b.base_orig && sparse::same_inputs(a, b);
    }
    if (!same)
      fprintf(stderr, "MIXAR_DEG_EVAL stage=scene result=mismatch\n");
    return same;
  }
};
