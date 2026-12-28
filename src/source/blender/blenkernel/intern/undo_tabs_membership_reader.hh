/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside blender after PartialState. */

bool BKE_undo_tabs_disposable_base(const void *slot)
{
  return g_partial.membership && g_partial.membership->derived.contains(slot);
}

void BKE_undo_tabs_detach_removed_bases(Main &main, bool live_batch)
{
  const auto &plan = g_partial.membership;
  if (!plan || plan->objects.is_empty()) {
    return;
  }
  /* Before batch publication all scenes are live. On the split path fresh scenes contain
   * file addresses. Detach before rescue can pull a retiring object and its
   * data back into Main through a retained scene's stale base. */
  for (Scene &scene : main.scenes) {
    if ((!live_batch && !(scene.id.tag & ID_TAG_UNDO_OLD_ID_REUSED_UNCHANGED)) ||
        !plan->scenes.contains(scene.id.session_uid))
    {
      continue;
    }
    for (ViewLayer &layer : scene.view_layers) {
      bool dirty = false;
      for (Base &base : layer.object_bases.items_mutable()) {
        if (!base.object || !plan->objects.contains(base.object)) {
          continue;
        }
        if (!dirty) {
          layer.runtime->object_bases_array_mutex.tag_dirty();
          layer.runtime->object_bases_array.clear();
          MEM_SAFE_DELETE(layer.runtime->object_bases_hash);
          dirty = true;
        }
        if (layer.basact == &base) {
          layer.basact = nullptr;
        }
        BLI_freelinkN(&layer.object_bases, &base);
      }
    }
  }
  plan->objects.clear();
}

void BKE_undo_tabs_sync_shared_layers(Main &main)
{
  const auto &plan = g_partial.membership;
  if (!plan || plan->scenes.is_empty()) {
    return;
  }
  /* Parent links have been rebuilt. Invalidate through every ancestor,
   * including retained master collections, also on the reference reader. */
  if (BKE_undo_tabs_reference_reader()) {
    for (Collection &collection : main.collections) {
      if (plan->collections.contains(collection.id.session_uid)) {
        BKE_collection_object_cache_free(&main, &collection, 0);
      }
    }
  }
  /* Collection sync normally defers hidden layers. Finish both removals
   * and arrivals now, before freeing the old Main. Graph restore rebuilds
   * relations and replays these tags on the extracted view-layer graphs. */
  for (Scene &scene : main.scenes) {
    if (plan->scenes.contains(scene.id.session_uid)) {
      BKE_scene_view_layers_synced_ensure(main, &scene);
      DEG_id_tag_update_ex(&main, &scene.id, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_BASE_FLAGS);
    }
  }
}
