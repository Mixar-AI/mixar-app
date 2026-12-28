/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace rna {
using blender::DEGBaseChanges;
using blender::ViewLayer;
struct Main {};
struct PointerRNA {
  blender::ID *owner_id;
  void *data;
};
Depsgraph *graph;
void DEG_id_tag_update(blender::ID *id, unsigned flags)
{
  assert(id == &graph->scene->id);
  blender::note_base_changes(graph, flags, DEG_UPDATE_SOURCE_USER_EDIT);
}
#include "active_update.inc"
}  // namespace rna

void remap_test()
{
  using blender::Base;
  IDNode a, b;
  Object first, second, disabled;
  sparse::Layer layer;
  layer.objects = {{a.id_orig, &first, &a}, {b.id_orig, &second, &b}};
  Base orig[2] = {{&a.object}, {&b.object}};
  Base copy[2] = {orig[0], orig[1]};
  orig[0].next = &orig[1];
  copy[0].next = &copy[1];
  sparse::Remap<Base> remap{{&layer}, copy, orig};
  assert(remap.consume(a.id_orig) == &first && !remap.complete());
  assert(remap.consume(b.id_orig) == &second && remap.complete());
  assert(a.mixar_base == copy && b.mixar_base == copy + 1);
  assert(copy[0].base_orig == orig && copy[1].base_orig == orig + 1);
  copy[0].object = &disabled;
  remap = {{&layer}, copy, orig};
  assert(!remap.consume(&disabled) && !remap.complete());
  assert(!remap.consume(b.id_orig) && !remap.complete());
  /* Misses must never allow a projection to certify the whole layer. */
  sparse::Cursor cursor{&layer};
  assert(!cursor.next(&disabled) && cursor.next(a.id_orig) && cursor.next(b.id_orig));
}

/* The same flush, pending counts, layer preparation, binding and scheduling as the
 * application. The stand-in copy uses contiguous storage and no Blender allocator. */
void layer_test()
{
  remap_test();
  constexpr int objects = 30000;
  Graph x((objects + 1) * 8, 8);
  auto &g = x.g;
  auto &layer = g.time.layer;
  Scene scene, copy;
  g.scene = &scene;
  g.scene_cow = &copy;
  g.view_layer = scene.view_layers.first();
  blender::ViewLayerRuntime runtime, eval_runtime;
  copy.view_layers.first()->runtime = &eval_runtime;
  g.view_layer->runtime = &runtime;
  auto &bases = g.view_layer->object_bases;
  auto &evaluated = copy.view_layers.first()->object_bases;
  auto &root = x.ops[0];
  x.ids[0].id_orig = &scene.id;
  g.lookup[&scene.id] = &x.ids[0];
  x.components[0].type = NodeType::LAYER_COLLECTIONS;
  root.opcode = OperationCode::VIEW_LAYER_EVAL;
  x.link(0, 1);
  std::vector<Object> copies(objects);
  for (int i = 1; i <= objects; ++i) {
    IDNode &id = x.ids[i];
    id.id_cow = &copies[i - 1];
    g.lookup[id.id_orig] = &id;
    layer.objects.push_back({id.id_orig, id.id_cow, &id});
    bases.push_back({&id.object});
    const int start = 8 * i;
    x.link(0, start);
    x.ops[start].opcode = OperationCode::OBJECT_FROM_LAYER_ENTRY;
    x.ops[start].evaluate = nullptr;
    x.ops[start + 1].opcode = OperationCode::OBJECT_BASE_FLAGS;
    auto callback = x.ops[start + 1].evaluate;
    x.ops[start + 1].evaluate = [&, i, callback](blender::Depsgraph *dg) {
      callback(dg);
      copies[i - 1].base_flag = evaluated[i - 1].flag;
      copies[i - 1].runtime->local_collections_bits = evaluated[i - 1].local_collections_bits;
      copies[i - 1].base_local_view_bits = evaluated[i - 1].local_view_bits;
      x.ids[i].object.base_flag = copies[i - 1].base_flag;
      x.ids[i].object.base_local_view_bits = copies[i - 1].base_local_view_bits;
    };
    x.components[start + 2].type = NodeType::VISIBILITY;
    x.ops[start + 2].opcode = OperationCode::VISIBILITY;
    x.ops[start + 3].opcode = OperationCode::SYNCHRONIZE_TO_ORIGINAL;
    for (int j = 0; j < 3; ++j)
      x.link(start + j, start + j + 1);
  }
  auto update = [&](int flags) {
    layer.tags = flags;
    x.tag(0);
    x.update();
  };
  update(0);
  assert(layer.bound && x.trace.size() == 3 * objects + 2);
  constexpr uint activation = ID_RECALC_SELECT | ID_RECALC_SYNC_TO_EVAL;
  auto notify = [&](uint flags) {
    blender::note_base_changes(&g, flags, DEG_UPDATE_SOURCE_USER_EDIT);
    x.ids[0].is_cow_explicitly_tagged |= (flags & ID_RECALC_SYNC_TO_EVAL) != 0;
  };
  auto activate = [&]() {
    blender::DEGBaseChanges scope(&scene.id, g.view_layer, {}, activation);
    notify(activation);
  };
  option("MIXAR_DEG_EVAL_VERIFY", true);
  g.view_layer->basact = &bases[11];
  activate();
  assert(!layer.unknown);
  update(layer.tags);
  assert(layer.inplace && x.trace.size() == 2 && copy.view_layers.first()->basact == &evaluated[11]);
  /* A transform and activation can share the flush only when the
   * moved object is covered by the scoped base list. */
  for (bool covered : {true, false}) {
    auto *base = &bases[11];
    blender::DEGBaseChanges scope(&scene.id, g.view_layer, {&base, 1}, activation);
    scope.transform_restore = true;
    notify(activation);
    x.tag(8 * (covered ? 12 : 13));
    update(layer.tags);
    assert(layer.inplace == covered && !layer.transform_restore);
    assert(x.trace.size() == (covered ? 5 : 3 * objects + 2));
  }
  /* A complete restore keeps extra dirty owners and repairs writeback
   * differences left by another graph without flushing every base. */
  for (int count : {1, 2}) {
    graph_count = count;
    if (count == 2) {
      bases[23].object->base_flag ^= 1;
    }
    auto *base = &bases[11];
    base->flag ^= 1;
    blender::DEGBaseChanges scope(&scene.id, g.view_layer, {&base, 1}, activation);
    scope.transform_restore = scope.complete_restore = true;
    notify(activation);
    x.tag(8 * 13);
    update(layer.tags);
    assert(layer.inplace && !layer.complete_restore);
    assert(x.trace.size() == size_t(count == 1 ? 8 : 11));
    assert(evaluated[11].flag == base->flag);
    assert(bases[23].object->base_flag == bases[23].flag);
  }
  /* An independent scene tag requires a normal copy, including all
   * non-base data. Only changed and independently dirty branches run. */
  {
    blender::DEGBaseChanges scope(&scene.id, g.view_layer, {}, activation);
    scope.transform_restore = scope.complete_restore = true;
    notify(activation);
  }
  for (int i = 0; i < objects; ++i) {
    evaluated[i].next = i + 1 < objects ? &evaluated[i + 1] : nullptr;
  }
  scene.property = 71;
  bases[22].flag ^= 1;
  notify(ID_RECALC_SYNC_TO_EVAL);
  assert(layer.complete_restore && layer.unknown);
  x.tag(8 * 13);
  update(layer.tags);
  assert(!layer.inplace && layer.filtered && copy.property == 71 && x.trace.size() == 8);
  assert(evaluated[22].flag == bases[22].flag);
  /* A batch can rebuild all nodes while preserving the evaluated list.
   * A stale correspondence must retain the full fan-out. */
  for (bool valid : {true, false}) {
    for (int i = 0; i < objects; ++i) {
      evaluated[i].next = i + 1 < objects ? &evaluated[i + 1] : nullptr;
      x.ids[i + 1].mixar_base = nullptr;
    }
    if (!valid) {
      evaluated[7].base_orig = nullptr;
    }
    evaluated[5].object = nullptr;
    bases[23].object->base_flag ^= 1;
    layer.bound = false;
    layer.source = nullptr;
    layer.reader = true;
    update(ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS);
    assert(!layer.reader && !layer.inplace && layer.filtered == valid);
    assert(x.trace.size() == size_t(valid ? 8 : 3 * objects + 2));
    assert(bases[23].object->base_flag == bases[23].flag);
  }
#include "sparse_reader_test.hh"
  graph_count = 1;
  rna::graph = &g;
  rna::PointerRNA ptr{&scene.id, g.view_layer};
  g.view_layer->basact = nullptr;
  rna::rna_LayerObjects_active_object_update(nullptr, &scene, &ptr);
  assert(layer.tags == (activation | ID_RECALC_PARAMETERS) && !layer.unknown);
  update(layer.tags);
  assert(layer.inplace && x.trace.size() == 2 && !copy.view_layers.first()->basact);
  /* No scope. The operator changed both selection and the active base. */
  g.view_layer->basact = &bases[12];
  bases[12].flag = 1;
  notify(activation);
  assert(layer.unknown);
  update(layer.tags);
  assert(layer.inplace && x.trace.size() == 5 && evaluated[12].flag == 1);
  assert(copy.view_layers.first()->basact == &evaluated[12]);
  option("MIXAR_DEG_EVAL_VERIFY", false);
  /* Identical aggregate bits, but one tag requests an unrelated copy. */
  for (bool first : {true, false}) {
    if (first) {
      activate();
    }
    notify(ID_RECALC_SYNC_TO_EVAL);
    if (!first) {
      activate();
    }
    assert(layer.tags == activation);
    update(layer.tags);
    assert(!layer.inplace && x.trace.size() == 3 * objects + 2);
  }
  scene.view_layers.single = false;
  blender::ViewLayer other;
  activate();
  {
    blender::DEGBaseChanges scope(&scene.id, &other, {}, activation);
    notify(activation);
  }
  update(layer.tags);
  assert(!layer.inplace);
  scene.view_layers.single = true;
  activate();
  notify(ID_RECALC_BASE_FLAGS);
  update(layer.tags);
  assert(!layer.inplace);
  bases[7].flag = 1;
  bases[7].local_view_bits = 5;
  bases[7].local_collections_bits = 4;
  layer.changes = {&bases[7], &bases[7]};
  g.view_layer->basact = &bases[7];
  for (int j = 0; j < 4; ++j) {
    x.ops[8 * 4 + j].flag |= DEPSOP_FLAG_NEEDS_UPDATE;
    g.time.work.add(&x.ops[8 * 4 + j]);
  }
  option("MIXAR_DEG_EVAL_VERIFY", true);
  update(ID_RECALC_SELECT);
  option("MIXAR_DEG_EVAL_VERIFY", false);
  assert(layer.inplace && !g.time.work.full && x.trace.size() == 8);
  assert(sparse::same_inputs(bases[7], evaluated[7]));
  assert(copy.view_layers.first()->basact == &evaluated[7]);
  g.view_layer->basact = nullptr;
  scene.property = 93;
  scene.customdata_mask = 7;
  scene.customdata_mask_modal = 5;
  scene.r = {-2, 0.25f};
  copy.r = {-1, -0.75f};
  update(ID_RECALC_PARAMETERS | ID_RECALC_SYNC_TO_EVAL);
  assert(!copy.view_layers.first()->basact && x.trace.size() == 2);
  assert(copy.property == 93);
  assert(copy.customdata_mask == 7 && copy.customdata_mask_modal == 5);
  assert(copy.r.cfra == -2 && copy.r.subframe == 0.25f);
  g.view_layer->basact = &bases[2];
  bases[2].object->mode = OB_MODE_PARTICLE_EDIT;
  update(ID_RECALC_SELECT);
  assert(!layer.inplace && x.trace.size() == 3 * objects + 2);
  bases[2].object->mode = OB_MODE_OBJECT;
  g.view_layer->basact = nullptr;
  layer.unknown = true;
  bases[4].flag = 1;
  update(ID_RECALC_SELECT);
  assert(layer.inplace && x.trace.size() == 5 && evaluated[4].flag == 1);
  std::swap(bases[5], bases[6]);
  ++runtime.object_bases_array_mutex.generation;
  update(ID_RECALC_BASE_FLAGS);
  assert(!layer.inplace && x.trace.size() == 3 * objects + 2);
  std::swap(bases[5], bases[6]);
  ++runtime.object_bases_array_mutex.generation;
  update(ID_RECALC_BASE_FLAGS);
  assert(!layer.inplace);
  ++eval_runtime.object_bases_array_mutex.generation;
  update(ID_RECALC_SELECT);
  assert(!layer.inplace);
  scene.adt = true;
  update(ID_RECALC_SELECT);
  assert(!layer.inplace && x.trace.size() == 3 * objects + 2);
  std::swap(bases[5], bases[6]);
  ++runtime.object_bases_array_mutex.generation;
  update(ID_RECALC_BASE_FLAGS);
  assert(!layer.inplace);
  scene.adt = false;
  g.is_active = false;
  update(ID_RECALC_SELECT);
  assert(!layer.bound);
  g.is_active = true;
  update(0);
  assert(layer.bound);
  /* An invalid snapshot and an omitted base both require the complete stock fan-out. */
  option("MIXAR_DEG_EVAL_VERIFY", true);
  SceneSnapshot::inject_invalid = true;
  update(ID_RECALC_SELECT);
  assert(g.time.work.full && !layer.bound && x.trace.size() == 3 * objects + 2);
  update(0);
  assert(layer.bound);
  SceneSnapshot::inject_difference = true;
  update(ID_RECALC_SELECT);
  assert(g.time.work.full && !layer.bound && x.trace.size() == 3 * objects + 2);
  update(0);
  /* Both input objects agree, but an independent flag evaluation detects a
   * missing callback on a hierarchy patch. */
  auto live_nodes = std::move(layer.objects);
  layer.topology_changed();
  layer.objects = std::move(live_nodes);
  g.time.work.topology_changed();
  copies[9].visibility_flag = bases[9].object->visibility_flag = 77;
  update(ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS);
  assert(g.time.work.full && x.trace.size() == 3 * objects + 2);
  copies[9].visibility_flag = bases[9].object->visibility_flag = 0;
  update(0);
  /* This omission used to be invisible to both stage plans. */
  bases[13].local_view_bits = 1;
  update(ID_RECALC_SELECT);
  assert(g.time.work.full && evaluated[13].local_view_bits == 1 && !layer.bound);
  assert(x.trace.size() == 3 * objects + 2);
  option("MIXAR_DEG_EVAL_VERIFY", false);
  update(0);
  assert(layer.bound);
  x.link(8 * 4 + 2, 8 * 5 + 4);
  layer.source = nullptr;
  update(0);
  update(ID_RECALC_SELECT);
  assert(layer.filtered && x.trace.size() == 6);
  x.ops[8 * 4 + 2].outlinks.pop_back();
  x.ops[8 * 5 + 4].inlinks.pop_back();
  layer.source = nullptr;
  update(0);
  std::vector<double> active_ms;
  for (int i = 0; i < 23; ++i) {
    g.view_layer->basact = &bases[i * 1027];
    const auto start = std::chrono::steady_clock::now();
    activate();
    update(layer.tags);
    const auto stop = std::chrono::steady_clock::now();
    assert(x.trace.size() == 2 && copy.view_layers.first()->basact == &evaluated[i * 1027]);
    if (i >= 2)
      active_ms.push_back(std::chrono::duration<double, std::milli>(stop - start).count());
  }
  std::sort(active_ms.begin(), active_ms.end());
  printf("bases=%d update=active callbacks=2 median_ms=%.6f\n", objects, active_ms[10]);
  for (int scenario = 0; scenario < 3; ++scenario) {
    std::vector<double> ms;
    for (int j = 0; j < 23; ++j) {
      const int index = 17 + j * 137;
      if (scenario == 0) {
        bases[index].flag ^= 1;
        bases[index - 1].flag ^= 1;
        layer.changes = {&bases[index], &bases[index - 1]};
        g.view_layer->basact = &bases[index];
      }
      else {
        /* Model the post-builder boundary. Drop the old bindings, remove a row or
         * supply a freshly allocated node with no evaluated base. */
        if (scenario == 1) {
          x.ids[objects].mixar_base = nullptr;
          bases.push_back({&x.ids[objects].object});
          layer.objects.push_back(
              {x.ids[objects].id_orig, x.ids[objects].id_cow, &x.ids[objects]});
          x.link(0, objects * 8);
        }
        else {
          bases.pop_back();
          layer.objects.pop_back();
          root.outlinks.pop_back();
          x.ops[objects * 8].inlinks.pop_back();
        }
        auto live = std::move(layer.objects);
        layer.topology_changed();
        g.time.work.topology_changed();
        layer.objects = std::move(live);
      }
      auto start = std::chrono::steady_clock::now();
      update(scenario ? ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS : ID_RECALC_SELECT);
      auto end = std::chrono::steady_clock::now();
      assert(layer.filtered && layer.bound);
      assert(x.trace.size() == (scenario == 0 ? 8 : scenario == 1 ? 5 : 2));
      assert(bases.size() == evaluated.size());
      assert(sparse::same_inputs(bases[index], evaluated[index]));
      if (j >= 2)
        ms.push_back(std::chrono::duration<double, std::milli>(end - start).count());
      if (scenario == 1) {
        bases.pop_back();
        layer.objects.pop_back();
        root.outlinks.pop_back();
        x.ops[objects * 8].inlinks.pop_back();
      }
      else if (scenario == 2) {
        bases.push_back({&x.ids[objects].object});
        layer.objects.push_back({x.ids[objects].id_orig, x.ids[objects].id_cow, &x.ids[objects]});
        x.link(0, objects * 8);
      }
    }
    std::sort(ms.begin(), ms.end());
    printf("bases=%d update=%s callbacks=%zu median_ms=%.6f\n",
           objects,
           scenario == 0 ? "select" :
           scenario == 1 ? "append" :
                           "remove",
           x.trace.size(),
           ms[ms.size() / 2]);
    if (scenario == 0) {
      bases.pop_back();
      layer.objects.pop_back();
      root.outlinks.pop_back();
      x.ops[objects * 8].inlinks.pop_back();
    }
    if (scenario == 1) {
      bases.push_back({&x.ids[objects].object});
      layer.objects.push_back({x.ids[objects].id_orig, x.ids[objects].id_cow, &x.ids[objects]});
      x.link(0, objects * 8);
    }
  }
}
