/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Preserve the scene iterator's first occurrence order, including multiply
 * linked objects. Read value rows in parallel, then join before creating
 * any Python objects. No RNA or ID address survives the call. */
static PyObject *ordered_history(Main &main, Scene &scene)
{
  const char *policy = std::getenv("MIXAR_UNDO_WALK");
  if (policy && STREQ(policy, "0")) {
    if (!main.libraries.is_empty()) {
      return objects(main, &scene);
    }
    return objects(main, &scene, true);
  }
  Vector<Collection *> collections;
  FOREACH_SCENE_COLLECTION_BEGIN (&scene, collection) {
    collections.append(collection);
  }
  FOREACH_SCENE_COLLECTION_END;
  struct Part {
    Vector<Object *> objects;
  };
  Array<Part> parts(collections.size());
  threading::isolate_task([&] {
    threading::parallel_for(collections.index_range(), 4, [&](IndexRange range) {
      for (const int64_t i : range) {
        for (const CollectionObject &link : collections[i]->gobject) {
          parts[i].objects.append(link.ob);
        }
      }
    });
  });
  int64_t size = 0;
  for (const Part &part : parts) {
    size += part.objects.size();
  }
  Vector<Object *> owners;
  owners.reserve(size);
  Set<Object *> seen;
  seen.reserve(size);
  for (const Part &part : parts) {
    for (Object *ob : part.objects) {
      if (ID_IS_LINKED(&ob->id)) {
        return objects(main, &scene);
      }
      if (seen.add(ob)) {
        owners.append(ob);
      }
    }
  }
  auto state = std::make_unique<Snapshot>();
  state->ordered = state->lazy = true;
  state->linear.resize(owners.size());
  Array<Vector<Material *, 1>> slots(owners.size());
  threading::isolate_task([&] {
    threading::parallel_for(owners.index_range(), 256, [&](IndexRange range) {
      for (const int64_t i : range) {
        Object &ob = *owners[i];
        state->linear[i] = {ob.id.name + 2, snapshot_row(ob, true)};
        history_materials(ob, [&](Material *mat) { slots[i].append(mat); });
      }
    });
  });
  PyObject *details = PyList_New(0);
  if (!details) {
    return nullptr;
  }
  for (const int64_t i : owners.index_range()) {
    for (Material *mat : slots[i]) {
      if (ID_IS_LINKED(&mat->id)) {
        Py_DECREF(details);
        return objects(main, &scene);
      }
      /* Repeated occurrences of the same local ID have identical values. */
      if (!state->node_counts.contains(mat->id.session_uid)) {
        record_material(*state, mat);
      }
    }
    if (state->linear[i].second.detail && !append_id(details, owners[i]->id)) {
      Py_DECREF(details);
      return nullptr;
    }
  }
  return Py_BuildValue("NN", wrap(std::move(state)), details);
}
