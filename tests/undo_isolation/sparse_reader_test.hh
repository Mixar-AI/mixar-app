/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside layer_test. */
  /* Both the layer and the hierarchy are tagged on reader restoration.
   * Relocated originals must be paired by their current evaluated owners. */
  {
    const int offset = 8 * 20;
    {
      auto &owner = x.ids[1];
      blender::Base original{&owner.object}, old{&copies[0], &original};
      const auto visible = g.use_visibility_optimization;
      g.has_animated_visibility = g.use_visibility_optimization = true;
      owner.is_enabled_on_eval = false;
      auto clean = [&] { return sparse::reader_base_clean(g, owner, old, original); };
      assert(clean());
      owner.is_enabled_on_eval = true;
      assert(!clean());
      g.use_visibility_optimization = false;
      assert(clean());
      owner.is_cow_explicitly_tagged = true;
      assert(!clean());
      owner.is_cow_explicitly_tagged = false;
      g.has_animated_visibility = false;
      g.use_visibility_optimization = visible;
    }
    std::vector<decltype(root.evaluate)> callbacks_before;
    for (int i = 8; i <= 8 * objects; i += 8) {
      x.ops[i + 4].opcode = OperationCode::HIERARCHY;
      for (int j : {i + 4, i + 7}) {
        callbacks_before.push_back(std::exchange(x.ops[j].evaluate, nullptr));
      }
      x.link(0, i + 4);
      x.link(i + 4, i + 5);
      x.link(i + 5, i + 7);
      x.link(i + 6, i + 7);
      auto &shading = x.components[i + 5];
      shading.type = NodeType::SHADING;
      x.ops[i + 5].opcode = OperationCode::LIGHT_LINKING_UPDATE;
      x.ops[i + 6].opcode = OperationCode::SHADING;
      x.ops[i + 7].opcode = OperationCode::SHADING_DONE;
      for (int j : {i + 6, i + 7}) {
        x.ops[j].owner = &shading;
        shading.operations.append(&x.ops[j]);
      }
    }
    blender::Collection master, evaluated_master;
    blender::LayerCollection live_root, evaluated_root;
    live_root.collection = scene.master_collection = &master;
    evaluated_root.collection = copy.master_collection = &evaluated_master;
    g.view_layer->layer_collections.head = &live_root;
    copy.view_layers.first()->layer_collections.head = &evaluated_root;
    for (int variant = 0; variant < 8; ++variant) {
      for (int i = 0; i < objects; ++i) {
        evaluated[i].next = i + 1 < objects ? &evaluated[i + 1] : nullptr;
        evaluated[i].base_orig = reinterpret_cast<blender::Base *>(uintptr_t(1));
      }
      layer.reader = true;
      layer.bound = false;
      g.light_linking_cache.active = variant == 1;
      copies[19].light_linking = variant == 2;
      if (variant == 3) {
        x.tag(offset + 6);
      }
      if (variant == 4) {
        x.link(offset + 5, 2);
      }
      if (variant == 5) {
        std::swap(evaluated[3].object, evaluated[4].object);
      }
      evaluated_root.flag = variant == 6;
      if (variant == 7) {
        /* A second input may flush shading after the user-tagged hierarchy. */
        x.link(2, offset + 6);
        x.tag(0);
        x.tag(2, false);
        layer.tags = ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS;
        x.update();
        assert(!g.time.work.full);
        x.ops[2].outlinks.pop_back();
        x.ops[offset + 6].inlinks.pop_back();
      }
      else {
        update(ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS);
      }
      assert(layer.filtered == (variant < 5 || variant == 7));
      const int callbacks[] = {2, 2 * objects + 2, 4, 4, 5, 5 * objects + 2, 5 * objects + 2, 5};
      assert(x.trace.size() == size_t(callbacks[variant]));
      if (variant == 4) {
        x.ops[offset + 5].outlinks.pop_back();
        x.ops[2].inlinks.pop_back();
      }
      assert(evaluated[19].base_orig == &bases[19]);
    }
    g.view_layer->layer_collections.head = copy.view_layers.first()->layer_collections.head = nullptr;
    scene.master_collection = copy.master_collection = nullptr;
    for (int i = 8; i <= 8 * objects; i += 8) {
      root.outlinks.pop_back();
      for (int j = i + 4; j <= i + 7; ++j) {
        x.ops[j].inlinks.clear();
        x.ops[j].outlinks.clear();
        x.ops[j].owner = &x.components[j];
        x.ops[j].opcode = OperationCode::NORMAL;
      }
      x.components[i + 5].operations.resize(1);
      x.components[i + 5].type = NodeType::GEOMETRY;
      x.ops[i + 4].evaluate = std::move(callbacks_before[i / 4 - 2]);
      x.ops[i + 7].evaluate = std::move(callbacks_before[i / 4 - 1]);
    }
    layer.source = nullptr;
    update(0);
  }
