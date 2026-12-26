/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* -------------------------------------------------------------------- */
/** \name Object Visibility
 * \{ */

void BKE_base_set_visible(
    const Main &bmain, Scene *scene, ViewLayer *view_layer, Base *base, bool extend)
{
  if (!extend) {
    /* Make only one base visible. */
    BKE_view_layer_synced_ensure(bmain, scene, view_layer);
    for (Base &other : *BKE_view_layer_object_bases_get(view_layer)) {
      other.flag |= BASE_HIDDEN;
    }

    base->flag &= ~BASE_HIDDEN;
  }
  else {
    /* Toggle visibility of one base. */
    base->flag ^= BASE_HIDDEN;
  }

  BKE_view_layer_need_resync_tag(view_layer);
}

bool BKE_base_is_visible(const View3D *v3d, const Base *base)
{
  if ((base->flag & BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT) == 0) {
    return false;
  }

  if (v3d == nullptr) {
    return base->flag & BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT;
  }

  if ((v3d->localvd) && ((v3d->local_view_uid & base->local_view_bits) == 0)) {
    return false;
  }

  if (((1 << (base->object->type)) & v3d->object_type_exclude_viewport) != 0) {
    return false;
  }

  if (v3d->flag & V3D_LOCAL_COLLECTIONS) {
    return (v3d->local_collections_uid & base->local_collections_bits) != 0;
  }

  return base->flag & BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT;
}

bool BKE_object_is_visible_in_viewport_ex(const View3D *v3d,
                                          const Object *ob,
                                          const ObjectType ob_type)
{
  BLI_assert(v3d != nullptr);

  if (ob->visibility_flag & OB_HIDE_VIEWPORT) {
    return false;
  }

  if ((v3d->object_type_exclude_viewport & (1 << ob_type)) != 0) {
    return false;
  }

  if (v3d->localvd && ((v3d->local_view_uid & ob->base_local_view_bits) == 0)) {
    return false;
  }

  if ((v3d->flag & V3D_LOCAL_COLLECTIONS) &&
      ((v3d->local_collections_uid & ob->runtime->local_collections_bits) == 0))
  {
    return false;
  }

  /* If not using local collection the object may still be in a hidden collection. */
  if ((v3d->flag & V3D_LOCAL_COLLECTIONS) == 0) {
    return (ob->base_flag & BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT) != 0;
  }

  return true;
}

bool BKE_object_is_visible_in_viewport(const View3D *v3d, const Object *ob)
{
  return BKE_object_is_visible_in_viewport_ex(v3d, ob, ob->type);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Isolation & Local View
 * \{ */

static void layer_collection_flag_set_recursive(LayerCollection *lc,
                                                const eLayerCollection_Flag flag)
{
  lc->flag |= flag;
  for (LayerCollection &lc_iter : lc->layer_collections) {
    layer_collection_flag_set_recursive(&lc_iter, flag);
  }
}

static void layer_collection_flag_unset_recursive(LayerCollection *lc,
                                                  const eLayerCollection_Flag flag)
{
  lc->flag &= ~flag;
  for (LayerCollection &lc_iter : lc->layer_collections) {
    layer_collection_flag_unset_recursive(&lc_iter, flag);
  }
}

void BKE_layer_collection_isolate_global(Scene * /*scene*/,
                                         ViewLayer *view_layer,
                                         LayerCollection *lc,
                                         bool extend)
{
  LayerCollection *lc_master = view_layer->layer_collections.first();
  bool hide_it = extend && (lc->runtime_flag & LAYER_COLLECTION_VISIBLE_VIEW_LAYER);

  if (!extend) {
    /* Hide all collections. */
    for (LayerCollection &lc_iter : lc_master->layer_collections) {
      layer_collection_flag_set_recursive(&lc_iter, LAYER_COLLECTION_HIDE);
    }
  }

  /* Make all the direct parents visible. */
  if (hide_it) {
    lc->flag |= LAYER_COLLECTION_HIDE;
  }
  else {
    LayerCollection *lc_parent = lc;
    for (LayerCollection &lc_iter : lc_master->layer_collections) {
      if (BKE_layer_collection_has_layer_collection(&lc_iter, lc)) {
        lc_parent = &lc_iter;
        break;
      }
    }

    while (lc_parent != lc) {
      lc_parent->flag &= ~LAYER_COLLECTION_HIDE;

      for (LayerCollection &lc_iter : lc_parent->layer_collections) {
        if (BKE_layer_collection_has_layer_collection(&lc_iter, lc)) {
          lc_parent = &lc_iter;
          break;
        }
      }
    }

    /* Make all the children visible, but respect their disable state. */
    layer_collection_flag_unset_recursive(lc, LAYER_COLLECTION_HIDE);

    BKE_layer_collection_activate(view_layer, lc);
  }

  BKE_view_layer_need_resync_tag(view_layer);
}

static void layer_collection_local_visibility_set_recursive(LayerCollection *layer_collection,
                                                            const int local_collections_uid)
{
  layer_collection->local_collections_bits |= local_collections_uid;
  for (LayerCollection &child : layer_collection->layer_collections) {
    layer_collection_local_visibility_set_recursive(&child, local_collections_uid);
  }
}

static void layer_collection_local_visibility_unset_recursive(LayerCollection *layer_collection,
                                                              const int local_collections_uid)
{
  layer_collection->local_collections_bits &= ~local_collections_uid;
  for (LayerCollection &child : layer_collection->layer_collections) {
    layer_collection_local_visibility_unset_recursive(&child, local_collections_uid);
  }
}

static void layer_collection_local_sync(const Main &bmain,
                                        const Scene *scene,
                                        ViewLayer *view_layer,
                                        LayerCollection *layer_collection,
                                        const ushort local_collections_uid,
                                        bool visible)
{
  if ((layer_collection->local_collections_bits & local_collections_uid) == 0) {
    visible = false;
  }

  if (visible) {
    for (CollectionObject &cob : layer_collection->collection->gobject) {
      if (cob.ob == nullptr) {
        continue;
      }

      BKE_view_layer_synced_ensure(bmain, scene, view_layer);
      Base *base = BKE_view_layer_base_find(view_layer, cob.ob);
      base->local_collections_bits |= local_collections_uid;
    }
  }

  for (LayerCollection &child : layer_collection->layer_collections) {
    if ((child.flag & LAYER_COLLECTION_EXCLUDE) == 0) {
      layer_collection_local_sync(
          bmain, scene, view_layer, &child, local_collections_uid, visible);
    }
  }
}

bool BKE_layer_collection_local_sync(const Main &bmain,
                                     const Scene *scene,
                                     ViewLayer *view_layer,
                                     const View3D *v3d)
{
  /* A shared child can now contain an object absent from the frozen base map. */
  if (view_layer->runtime && view_layer->runtime->inspection_frozen) {
    return true;
  }
  if (bmain.no_resync > 0) {
    return false;
  }

  const ushort local_collections_uid = v3d->local_collections_uid;

  /* Reset flags and set the bases visible by default. */
  BKE_view_layer_synced_ensure(bmain, scene, view_layer);
  for (Base &base : *BKE_view_layer_object_bases_get(view_layer)) {
    base.local_collections_bits &= ~local_collections_uid;
  }

  for (LayerCollection &layer_collection : view_layer->layer_collections) {
    layer_collection_local_sync(
        bmain, scene, view_layer, &layer_collection, local_collections_uid, true);
  }

  return true;
}

bool BKE_layer_collection_local_sync_all(const Main *bmain)
{
  if (bmain->no_resync > 0) {
    return false;
  }

  bool is_all_resynced = true;
  for (Scene &scene : bmain->scenes) {
    for (ViewLayer &view_layer : scene.view_layers) {
      for (bScreen &screen : bmain->screens) {
        for (ScrArea &area : screen.areabase) {
          if (area.spacetype != SPACE_VIEW3D) {
            continue;
          }
          View3D *v3d = area.spacedata.first_as<View3D>();
          if (v3d->flag & V3D_LOCAL_COLLECTIONS) {
            if (!BKE_layer_collection_local_sync(*bmain, &scene, &view_layer, v3d)) {
              is_all_resynced = false;
            }
          }
        }
      }
    }
  }

  return is_all_resynced;
}

void BKE_layer_collection_isolate_local(const Main &bmain,
                                        const Scene *scene,
                                        ViewLayer *view_layer,
                                        const View3D *v3d,
                                        LayerCollection *lc,
                                        bool extend)
{
  LayerCollection *lc_master = view_layer->layer_collections.first();
  bool hide_it = extend && ((v3d->local_collections_uid & lc->local_collections_bits) != 0);

  if (!extend) {
    /* Hide all collections. */
    for (LayerCollection &lc_iter : lc_master->layer_collections) {
      layer_collection_local_visibility_unset_recursive(&lc_iter, v3d->local_collections_uid);
    }
  }

  /* Make all the direct parents visible. */
  if (hide_it) {
    lc->local_collections_bits &= ~(v3d->local_collections_uid);
  }
  else {
    LayerCollection *lc_parent = lc;
    for (LayerCollection &lc_iter : lc_master->layer_collections) {
      if (BKE_layer_collection_has_layer_collection(&lc_iter, lc)) {
        lc_parent = &lc_iter;
        break;
      }
    }

    while (lc_parent != lc) {
      lc_parent->local_collections_bits |= v3d->local_collections_uid;

      for (LayerCollection &lc_iter : lc_parent->layer_collections) {
        if (BKE_layer_collection_has_layer_collection(&lc_iter, lc)) {
          lc_parent = &lc_iter;
          break;
        }
      }
    }

    /* Make all the children visible. */
    layer_collection_local_visibility_set_recursive(lc, v3d->local_collections_uid);
  }

  BKE_layer_collection_local_sync(bmain, scene, view_layer, v3d);
}

static void layer_collection_bases_show_recursive(const Main &bmain,
                                                  const Scene *scene,
                                                  ViewLayer *view_layer,
                                                  LayerCollection *lc)
{
  if ((lc->flag & LAYER_COLLECTION_EXCLUDE) == 0) {
    BKE_view_layer_synced_ensure(bmain, scene, view_layer);
    for (CollectionObject &cob : lc->collection->gobject) {
      Base *base = BKE_view_layer_base_find(view_layer, cob.ob);
      base->flag &= ~BASE_HIDDEN;
    }
  }
  for (LayerCollection &lc_iter : lc->layer_collections) {
    layer_collection_bases_show_recursive(bmain, scene, view_layer, &lc_iter);
  }
}

static void layer_collection_bases_hide_recursive(const Main &bmain,
                                                  const Scene *scene,
                                                  ViewLayer *view_layer,
                                                  LayerCollection *lc)
{
  if ((lc->flag & LAYER_COLLECTION_EXCLUDE) == 0) {
    BKE_view_layer_synced_ensure(bmain, scene, view_layer);
    for (CollectionObject &cob : lc->collection->gobject) {
      Base *base = BKE_view_layer_base_find(view_layer, cob.ob);
      base->flag |= BASE_HIDDEN;
    }
  }
  for (LayerCollection &lc_iter : lc->layer_collections) {
    layer_collection_bases_hide_recursive(bmain, scene, view_layer, &lc_iter);
  }
}

void BKE_layer_collection_set_visible(const Main &bmain,
                                      const Scene *scene,
                                      ViewLayer *view_layer,
                                      LayerCollection *lc,
                                      const bool visible,
                                      const bool hierarchy)
{
  if (hierarchy) {
    if (visible) {
      layer_collection_flag_unset_recursive(lc, LAYER_COLLECTION_HIDE);
      layer_collection_bases_show_recursive(bmain, scene, view_layer, lc);
    }
    else {
      layer_collection_flag_set_recursive(lc, LAYER_COLLECTION_HIDE);
      layer_collection_bases_hide_recursive(bmain, scene, view_layer, lc);
    }
  }
  else {
    if (visible) {
      lc->flag &= ~LAYER_COLLECTION_HIDE;
    }
    else {
      lc->flag |= LAYER_COLLECTION_HIDE;
    }
  }
}

/**
 * Set layer collection hide/exclude/indirect flag on a layer collection.
 * recursively.
 */
static void layer_collection_flag_recursive_set(LayerCollection *lc,
                                                const eLayerCollection_Flag flag,
                                                const bool value,
                                                const bool restore_flag)
{
  if (flag == LAYER_COLLECTION_EXCLUDE) {
    /* For exclude flag, we remember the state the children had before
     * excluding and restoring it when enabling the parent collection again. */
    if (value) {
      if (restore_flag) {
        SET_FLAG_FROM_TEST(
            lc->flag, (lc->flag & LAYER_COLLECTION_EXCLUDE), LAYER_COLLECTION_PREVIOUSLY_EXCLUDED);
      }
      else {
        lc->flag &= ~LAYER_COLLECTION_PREVIOUSLY_EXCLUDED;
      }

      lc->flag |= flag;
    }
    else {
      if (!(lc->flag & LAYER_COLLECTION_PREVIOUSLY_EXCLUDED)) {
        lc->flag &= ~flag;
      }
    }
  }
  else {
    SET_FLAG_FROM_TEST(lc->flag, value, flag);
  }

  for (LayerCollection &nlc : lc->layer_collections) {
    layer_collection_flag_recursive_set(&nlc, flag, value, true);
  }
}

void BKE_layer_collection_set_flag(LayerCollection *lc,
                                   const eLayerCollection_Flag flag,
                                   const bool value)
{
  layer_collection_flag_recursive_set(lc, flag, value, false);
}

/* ---------------------------------------------------------------------- */

static LayerCollection *find_layer_collection_by_scene_collection(LayerCollection *lc,
                                                                  const Collection *collection)
{
  if (lc->collection == collection) {
    return lc;
  }

  for (LayerCollection &nlc : lc->layer_collections) {
    LayerCollection *found = find_layer_collection_by_scene_collection(&nlc, collection);
    if (found) {
      return found;
    }
  }
  return nullptr;
}

LayerCollection *BKE_layer_collection_first_from_scene_collection(const ViewLayer *view_layer,
                                                                  const Collection *collection)
{
  for (LayerCollection &layer_collection : view_layer->layer_collections) {
    LayerCollection *found = find_layer_collection_by_scene_collection(&layer_collection,
                                                                       collection);
    if (found != nullptr) {
      return found;
    }
  }
  return nullptr;
}

bool BKE_view_layer_has_collection(const ViewLayer *view_layer, const Collection *collection)
{
  return BKE_layer_collection_first_from_scene_collection(view_layer, collection) != nullptr;
}

bool BKE_scene_has_object(const Main &bmain, Scene *scene, Object *ob)
{
  for (ViewLayer &view_layer : scene->view_layers) {
    BKE_view_layer_synced_ensure(bmain, scene, &view_layer);
    Base *base = BKE_view_layer_base_find(&view_layer, ob);
    if (base) {
      return true;
    }
  }
  return false;
}

/** \} */
