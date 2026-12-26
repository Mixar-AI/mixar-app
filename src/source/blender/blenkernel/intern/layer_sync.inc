/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#ifndef NDEBUG
static bool view_layer_objects_base_cache_validate(ViewLayer *view_layer, LayerCollection *layer)
{
  bool is_valid = true;

  if (layer == nullptr) {
    layer = view_layer->layer_collections.first();
  }

  /* Only check for a collection's objects if its layer is not excluded. */
  if ((layer->flag & LAYER_COLLECTION_EXCLUDE) == 0) {
    for (CollectionObject &cob : layer->collection->gobject) {
      if (cob.ob == nullptr) {
        continue;
      }
      if (!view_layer->runtime->object_bases_hash->contains(cob.ob)) {
        CLOG_FATAL(
            &LOG,
            "Object '%s' from collection '%s' has no entry in view layer's object bases cache",
            cob.ob->id.name + 2,
            layer->collection->id.name + 2);
        is_valid = false;
        break;
      }
    }
  }

  if (is_valid) {
    for (LayerCollection &layer_child : layer->layer_collections) {
      if (!view_layer_objects_base_cache_validate(view_layer, &layer_child)) {
        is_valid = false;
        break;
      }
    }
  }

  return is_valid;
}
#else
static bool view_layer_objects_base_cache_validate(ViewLayer * /*view_layer*/,
                                                   LayerCollection * /*layer*/)
{
  return true;
}
#endif

void BKE_layer_collection_doversion_2_80(const Scene *scene, ViewLayer *view_layer)
{
  LayerCollection *first_layer_collection = view_layer->layer_collections.first();
  if (BLI_listbase_count_at_most(&view_layer->layer_collections, 2) > 1 ||
      first_layer_collection->collection != scene->master_collection)
  {
    /* In some cases (from older files) we do have a master collection, but no matching layer,
     * instead all the children of the master collection have their layer collections in the
     * viewlayer's list. This is not a valid situation, add a layer for the master collection and
     * add all existing first-level layers as children of that new master layer. */
    ListBaseT<LayerCollection> layer_collections = view_layer->layer_collections;
    view_layer->layer_collections.clear_no_delete();
    LayerCollection *master_layer_collection = layer_collection_add(&view_layer->layer_collections,
                                                                    scene->master_collection);
    master_layer_collection->layer_collections = layer_collections;
  }
}

bool BKE_layer_collection_sync(const Main &bmain, const Scene *scene, ViewLayer *view_layer)
{
  if (view_layer->runtime && view_layer->runtime->inspection_frozen) {
    return true;
  }
  if (bmain.no_resync > 0) {
    return false;
  }

  if (!scene->master_collection) {
    /* Happens for old files that don't have versioning applied yet. */
    return false;
  }

  if (view_layer->layer_collections.is_empty()) {
    /* In some cases (from older files, or when creating a new ViewLayer from
     * #BKE_view_layer_add), we do have a master collection, yet no matching layer. Create the
     * master one here, so that the rest of the code can work as expected. */
    layer_collection_add(&view_layer->layer_collections, scene->master_collection);
  }

#ifndef NDEBUG
  {
    BLI_assert_msg(view_layer->layer_collections.is_single(),
                   "ViewLayer's first level of children layer collections should always have "
                   "exactly one item");

    LayerCollection *first_layer_collection = view_layer->layer_collections.first();
    BLI_assert_msg(first_layer_collection->collection == scene->master_collection,
                   "ViewLayer's first layer collection should always be the one for the scene's "
                   "master collection");
  }
#endif

  /* Free cache. */
  view_layer->runtime->object_bases_array_mutex.tag_dirty();

  /* Create object to base hash if it does not exist yet. */
  if (!view_layer->runtime->object_bases_hash) {
    view_layer_bases_hash_create(view_layer, false);
  }

  /* Clear visible and selectable flags to be reset. */
  for (Base &base : view_layer->object_bases) {
    base.flag &= ~g_base_collection_flags;
    base.flag_from_collection &= ~g_base_collection_flags;
  }

  /* Generate temporary data representing the old layers hierarchy, and how well it matches the
   * new collections hierarchy. */
  BLI_mempool *layer_resync_mempool = BLI_mempool_create(
      sizeof(LayerCollectionResync), 1024, 1024, BLI_MEMPOOL_NOP);
  LayerCollectionResync *master_layer_resync = layer_collection_resync_create_recurse(
      nullptr, view_layer->layer_collections.first(), layer_resync_mempool);

  /* Clear the cached flag indicating if the view layer has a collection exporter set. */
  view_layer->flag &= ~VIEW_LAYER_HAS_EXPORT_COLLECTIONS;

  /* Generate new layer connections and object bases when collections changed. */
  ListBaseT<Base> new_object_bases{};
  const eLayerCollection_Flag parent_exclude{};
  const short parent_restrict = 0, parent_layer_restrict = 0;
  layer_collection_sync(view_layer,
                        master_layer_resync,
                        layer_resync_mempool,
                        &new_object_bases,
                        parent_exclude,
                        parent_restrict,
                        parent_layer_restrict,
                        ~0);

  layer_collection_resync_unused_layers_free(view_layer, master_layer_resync);
  BLI_mempool_destroy(layer_resync_mempool);
  master_layer_resync = nullptr;

  /* Any remaining object bases are to be removed. */
  for (Base &base : view_layer->object_bases) {
    if (view_layer->basact == &base) {
      view_layer->basact = nullptr;
    }

    if (base.object) {
      /* Those asserts are commented, since they are too expensive to perform even in debug, as
       * this layer resync function currently gets called way too often. */
#if 0
      BLI_assert(BLI_findindex(&new_object_bases, base) == -1);
      BLI_assert(BLI_findptr(&new_object_bases, base->object, offsetof(Base, object)) == nullptr);
#endif
      view_layer->runtime->object_bases_hash->remove(base.object);
    }
  }

  view_layer->object_bases.free_no_destruct();
  view_layer->object_bases = new_object_bases;

  view_layer_objects_base_cache_validate(view_layer, nullptr);

  for (Base &base : view_layer->object_bases) {
    BKE_base_eval_flags(&base);
  }

  /* Always set a valid active collection. */
  LayerCollection *active = view_layer->active_collection;
  if (active && layer_collection_hidden(view_layer, active)) {
    BKE_layer_collection_activate_parent(view_layer, active);
  }
  else if (active == nullptr) {
    view_layer->active_collection = view_layer->layer_collections.first();
  }

  return true;
}

bool BKE_scene_collection_sync(const Main &bmain, const Scene *scene)
{
  if (bmain.no_resync > 0) {
    return false;
  }

  for (ViewLayer &view_layer : scene->view_layers) {
    BKE_view_layer_need_resync_tag(&view_layer);
  }

  return true;
}

bool BKE_main_collection_sync(const Main *bmain)
{
  if (bmain->no_resync > 0) {
    return false;
  }

  /* TODO: if a single collection changed, figure out which
   * scenes it belongs to and only update those. */

  /* TODO: optimize for file load so only linked collections get checked? */

  bool is_all_resynced = true;
  for (const Scene *scene = bmain->scenes.first(); scene;
       scene = static_cast<const Scene *>(scene->id.next))
  {
    if (!BKE_scene_collection_sync(*bmain, scene)) {
      is_all_resynced = false;
    }
  }

  if (!BKE_layer_collection_local_sync_all(bmain)) {
    is_all_resynced = false;
  }
  return is_all_resynced;
}

bool BKE_main_collection_sync_remap(const Main *bmain)
{
  if (bmain->no_resync > 0) {
    return false;
  }

  /* On remapping of object or collection pointers free caches. */
  /* TODO: try to make this faster */

  BKE_main_collections_object_cache_free(bmain);

  for (Scene *scene = bmain->scenes.first(); scene; scene = static_cast<Scene *>(scene->id.next)) {
    if (scene->master_collection->runtime->inspection_frozen) {
      continue;
    }
    for (ViewLayer &view_layer : scene->view_layers) {
      view_layer.runtime->object_bases_array_mutex.tag_dirty();

      MEM_SAFE_DELETE(view_layer.runtime->object_bases_hash);

      /* Directly re-create the mapping here, so that we can also deal with duplicates in
       * `view_layer->object_bases` list of bases properly. This is the only place where such
       * duplicates should be fixed, and not considered as a critical error. */
      view_layer_bases_hash_create(&view_layer, true);
    }

    DEG_id_tag_update_ex(
        const_cast<Main *>(bmain), &scene->master_collection->id, ID_RECALC_SYNC_TO_EVAL);
    DEG_id_tag_update_ex(const_cast<Main *>(bmain), &scene->id, ID_RECALC_SYNC_TO_EVAL);
  }

  for (Collection *collection = bmain->collections.first(); collection;
       collection = static_cast<Collection *>(collection->id.next))
  {
    DEG_id_tag_update_ex(const_cast<Main *>(bmain), &collection->id, ID_RECALC_SYNC_TO_EVAL);
  }

  return BKE_main_collection_sync(bmain);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Object Selection
 * \{ */

bool BKE_layer_collection_objects_select(const Main &bmain,
                                         const Scene *scene,
                                         ViewLayer *view_layer,
                                         LayerCollection *lc,
                                         bool deselect)
{
  if (lc->collection->flag & COLLECTION_HIDE_SELECT) {
    return false;
  }

  bool changed = false;

  if (!(lc->flag & LAYER_COLLECTION_EXCLUDE)) {
    BKE_view_layer_synced_ensure(bmain, scene, view_layer);
    for (CollectionObject &cob : lc->collection->gobject) {
      Base *base = BKE_view_layer_base_find(view_layer, cob.ob);

      if (base) {
        if (deselect) {
          if (base->flag & BASE_SELECTED) {
            base->flag &= ~BASE_SELECTED;
            changed = true;
          }
        }
        else {
          if ((base->flag & BASE_SELECTABLE) && !(base->flag & BASE_SELECTED)) {
            base->flag |= BASE_SELECTED;
            changed = true;
          }
        }
      }
    }
  }

  for (LayerCollection &iter : lc->layer_collections) {
    changed |= BKE_layer_collection_objects_select(bmain, scene, view_layer, &iter, deselect);
  }

  return changed;
}

bool BKE_layer_collection_has_selected_objects(const Main &bmain,
                                               const Scene *scene,
                                               ViewLayer *view_layer,
                                               LayerCollection *lc)
{
  if (lc->collection->flag & COLLECTION_HIDE_SELECT) {
    return false;
  }

  if (!(lc->flag & LAYER_COLLECTION_EXCLUDE)) {
    BKE_view_layer_synced_ensure(bmain, scene, view_layer);
    for (CollectionObject &cob : lc->collection->gobject) {
      Base *base = BKE_view_layer_base_find(view_layer, cob.ob);

      if (base && (base->flag & BASE_SELECTED) &&
          (base->flag & BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT))
      {
        return true;
      }
    }
  }

  for (LayerCollection &iter : lc->layer_collections) {
    if (BKE_layer_collection_has_selected_objects(bmain, scene, view_layer, &iter)) {
      return true;
    }
  }

  return false;
}

bool BKE_layer_collection_has_layer_collection(LayerCollection *lc_parent,
                                               LayerCollection *lc_child)
{
  if (lc_parent == lc_child) {
    return true;
  }

  for (LayerCollection &lc_iter : lc_parent->layer_collections) {
    if (BKE_layer_collection_has_layer_collection(&lc_iter, lc_child)) {
      return true;
    }
  }
  return false;
}

/** \} */
