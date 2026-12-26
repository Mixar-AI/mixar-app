/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

bool mixar_remap_locked(Main *bmain, IDRemapper &mappings, int remap_flags, bool inspection);

/* Only the private scene and its own rig can qualify. An ordinary batch,
 * including a batch which also deletes user objects, keeps full remapping. */
static Scene *inspection_batch(const Set<ID *> &ids)
{
  if (ids.size() > 6) {
    return nullptr;
  }
  Scene *scene = nullptr;
  for (ID *id : ids) {
    if (id->id_type() == ID_SCE) {
      if (scene || !id_cast<Scene *>(id)->runtime ||
          !id_cast<Scene *>(id)->runtime->inspection_hidden)
      {
        return nullptr;
      }
      scene = id_cast<Scene *>(id);
    }
  }
  if (!scene || !scene->master_collection) {
    return nullptr;
  }
  Set<ID *> owned;
  owned.add(&scene->id);
  if (scene->world) {
    owned.add(reinterpret_cast<ID *>(scene->world));
  }
  for (const CollectionObject &member : scene->master_collection->gobject) {
    Object *ob = member.ob;
    if (ob && ids.contains(&ob->id) && ELEM(ob->type, OB_CAMERA, OB_LAMP) &&
        STRPREFIX(ob->id.name + 2, "_rv_"))
    {
      owned.add(&ob->id);
      owned.add(reinterpret_cast<ID *>(ob->data));
    }
  }
  for (ID *id : ids) {
    if (id->lib || id->override_library || !owned.contains(id)) {
      return nullptr;
    }
  }
  return scene;
}

/* A copied scene added reverse links to its embedded master. They do not
 * refer to a top-level ID and therefore are outside the ID remapper. */
static void inspection_detach_parents(Scene &scene)
{
  for (const CollectionChild &child : scene.master_collection->children) {
    if (child.collection) {
      auto &parents = child.collection->runtime->parents;
      for (CollectionParent &parent : parents.items_mutable()) {
        if (parent.collection == scene.master_collection) {
          BLI_freelinkN(&parents, &parent);
        }
      }
    }
  }
}
