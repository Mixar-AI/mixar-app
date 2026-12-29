/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* -------------------------------------------------------------------- */
/** \name Copy View Layer and Layer Collections
 * \{ */

static void layer_aov_copy_data(ViewLayer *view_layer_dst,
                                const ViewLayer *view_layer_src,
                                ListBaseT<ViewLayerAOV> *aovs_dst,
                                const ListBaseT<ViewLayerAOV> *aovs_src)
{
  BLI_duplicatelist(aovs_dst, aovs_src);

  ViewLayerAOV *aov_dst = aovs_dst->first();
  const ViewLayerAOV *aov_src = aovs_src->first();

  while (aov_dst != nullptr) {
    BLI_assert(aov_src);
    if (aov_src == view_layer_src->active_aov) {
      view_layer_dst->active_aov = aov_dst;
    }

    aov_dst = aov_dst->next;
    aov_src = aov_src->next;
  }
}

static void layer_lightgroup_copy_data(ViewLayer *view_layer_dst,
                                       const ViewLayer *view_layer_src,
                                       ListBaseT<ViewLayerLightgroup> *lightgroups_dst,
                                       const ListBaseT<ViewLayerLightgroup> *lightgroups_src)
{
  if (lightgroups_src != nullptr) {
    BLI_duplicatelist(lightgroups_dst, lightgroups_src);
  }

  ViewLayerLightgroup *lightgroup_dst = lightgroups_dst->first();
  const ViewLayerLightgroup *lightgroup_src = lightgroups_src->first();

  while (lightgroup_dst != nullptr) {
    BLI_assert(lightgroup_src);
    if (lightgroup_src == view_layer_src->active_lightgroup) {
      view_layer_dst->active_lightgroup = lightgroup_dst;
    }

    lightgroup_dst = lightgroup_dst->next;
    lightgroup_src = lightgroup_src->next;
  }
}

static void layer_collections_copy_data(ViewLayer *view_layer_dst,
                                        const ViewLayer *view_layer_src,
                                        ListBaseT<LayerCollection> *layer_collections_dst,
                                        const ListBaseT<LayerCollection> *layer_collections_src)
{
  BLI_duplicatelist(layer_collections_dst, layer_collections_src);

  LayerCollection *layer_collection_dst = layer_collections_dst->first();
  const LayerCollection *layer_collection_src = layer_collections_src->first();

  while (layer_collection_dst != nullptr) {
    layer_collections_copy_data(view_layer_dst,
                                view_layer_src,
                                &layer_collection_dst->layer_collections,
                                &layer_collection_src->layer_collections);

    if (layer_collection_src == view_layer_src->active_collection) {
      view_layer_dst->active_collection = layer_collection_dst;
    }

    layer_collection_dst = layer_collection_dst->next;
    layer_collection_src = layer_collection_src->next;
  }
}

void BKE_view_layer_copy_data(Scene *scene_dst,
                              const Scene * /*scene_src*/,
                              ViewLayer *view_layer_dst,
                              const ViewLayer *view_layer_src,
                              const int flag)
{
  BLI_assert_msg(view_layer_dst->runtime == view_layer_src->runtime,
                 "view_layer_dst must be a shallow copy of view_layer_src");
  view_layer_dst->runtime = MEM_new<ViewLayerRuntime>(__func__);
  if ((flag & LIB_ID_COPY_SET_COPIED_ON_WRITE) && view_layer_src->runtime) {
    view_layer_dst->runtime->inspection_frozen = view_layer_src->runtime->inspection_frozen;
  }

  if (view_layer_dst->id_properties != nullptr) {
    view_layer_dst->id_properties = IDP_CopyProperty_ex(view_layer_dst->id_properties, flag);
  }
  if (view_layer_dst->system_properties != nullptr) {
    view_layer_dst->system_properties = IDP_CopyProperty_ex(view_layer_dst->system_properties,
                                                            flag);
  }
  BKE_freestyle_config_copy(
      &view_layer_dst->freestyle_config, &view_layer_src->freestyle_config, flag);

  view_layer_dst->stats = nullptr;

  /* Copy layer collections and object bases. */
  /* Inline #BLI_duplicatelist and update the active base. */
  view_layer_dst->object_bases.clear_no_delete();
  BLI_assert_msg((view_layer_src->flag & VIEW_LAYER_OUT_OF_SYNC) == 0,
                 "View Layer Object Base out of sync, invoke BKE_view_layer_synced_ensure.");
  for (const Base &base_src : view_layer_src->object_bases) {
    Base *base_dst = MEM_dupalloc(&base_src);
    BLI_addtail(&view_layer_dst->object_bases, base_dst);
    if (view_layer_src->basact == &base_src) {
      view_layer_dst->basact = base_dst;
    }
  }

  view_layer_dst->active_collection = nullptr;
  layer_collections_copy_data(view_layer_dst,
                              view_layer_src,
                              &view_layer_dst->layer_collections,
                              &view_layer_src->layer_collections);

  LayerCollection *lc_scene_dst = view_layer_dst->layer_collections.first();
  lc_scene_dst->collection = scene_dst->master_collection;

  view_layer_dst->aovs.clear_no_delete();
  layer_aov_copy_data(
      view_layer_dst, view_layer_src, &view_layer_dst->aovs, &view_layer_src->aovs);

  view_layer_dst->lightgroups.clear_no_delete();
  layer_lightgroup_copy_data(
      view_layer_dst, view_layer_src, &view_layer_dst->lightgroups, &view_layer_src->lightgroups);

  if ((flag & LIB_ID_CREATE_NO_USER_REFCOUNT) == 0) {
    id_us_plus(id_cast<ID *>(view_layer_dst->mat_override));
  }
}

void BKE_view_layer_rename(Main *bmain, Scene *scene, ViewLayer *view_layer, const char *newname)
{
  char oldname[sizeof(view_layer->name)];

  STRNCPY(oldname, view_layer->name);

  STRNCPY_UTF8(view_layer->name, newname);
  BLI_uniquename(&scene->view_layers,
                 view_layer,
                 DATA_("ViewLayer"),
                 '.',
                 offsetof(ViewLayer, name),
                 sizeof(view_layer->name));

  for (const SceneCompositorEffect &effect : scene->compositor_effects) {
    if (!effect.node_group || ID_MISSING(effect.node_group)) {
      continue;
    }

    int index = BLI_findindex(&scene->view_layers, view_layer);

    for (bNode *node : effect.node_group->all_nodes()) {
      if (node->type_legacy == CMP_NODE_R_LAYERS && node->id == nullptr) {
        if (node->custom1 == index) {
          STRNCPY_UTF8(node->name, view_layer->name);
        }
      }
    }
  }

  /* Fix all the animation data and windows which may link to this. */
  BKE_animdata_fix_paths(scene->id,
                         "view_layers",
                         RNA_path_name_to_infix(oldname),
                         RNA_path_name_to_infix(view_layer->name),
                         /*verify_paths=*/true,
                         *bmain);

  /* WM can be missing on startup. */
  wmWindowManager *wm = bmain->wm.first();
  if (wm) {
    for (wmWindow &win : wm->windows) {
      if (win.scene == scene && STREQ(win.view_layer_name, oldname)) {
        STRNCPY_UTF8(win.view_layer_name, view_layer->name);
      }
    }
  }

  /* Update any sequencer scene strips referencing this view layer by name. */
  seq::relations_update_view_layer_scene_strips(bmain, scene, oldname, view_layer->name);

  /* Dependency graph uses view layer name based lookups. */
  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);
}

/* LayerCollection */

/**
 * Recursively get the collection for a given index
 */
static LayerCollection *collection_from_index(ListBaseT<LayerCollection> *lb,
                                              const int number,
                                              int *i)
{
  for (LayerCollection &lc : *lb) {
    if (*i == number) {
      return &lc;
    }

    (*i)++;
  }

  for (LayerCollection &lc : *lb) {
    LayerCollection *lc_nested = collection_from_index(&lc.layer_collections, number, i);
    if (lc_nested) {
      return lc_nested;
    }
  }
  return nullptr;
}

/**
 * Determine if a collection is hidden, viewport visibility restricted, or excluded
 */
static bool layer_collection_hidden(ViewLayer *view_layer, LayerCollection *lc)
{
  if (lc->flag & LAYER_COLLECTION_EXCLUDE) {
    return true;
  }

  /* Check visibility restriction flags */
  if (lc->flag & LAYER_COLLECTION_HIDE || lc->collection->flag & COLLECTION_HIDE_VIEWPORT) {
    return true;
  }

  /* Restriction flags stay set, so we need to check parents */
  CollectionParent *parent = lc->collection->runtime->parents.first();

  if (parent) {
    lc = BKE_layer_collection_first_from_scene_collection(view_layer, parent->collection);

    return lc && layer_collection_hidden(view_layer, lc);
  }

  return false;
}

LayerCollection *BKE_layer_collection_from_index(ViewLayer *view_layer, const int index)
{
  int i = 0;
  return collection_from_index(&view_layer->layer_collections, index, &i);
}

LayerCollection *BKE_layer_collection_get_active(ViewLayer *view_layer)
{
  return view_layer->active_collection;
}

bool BKE_layer_collection_activate(ViewLayer *view_layer, LayerCollection *lc)
{
  if (lc->flag & LAYER_COLLECTION_EXCLUDE) {
    return false;
  }

  view_layer->active_collection = lc;
  return true;
}

LayerCollection *BKE_layer_collection_activate_parent(ViewLayer *view_layer, LayerCollection *lc)
{
  CollectionParent *parent = lc->collection->runtime->parents.first();

  if (parent) {
    lc = BKE_layer_collection_first_from_scene_collection(view_layer, parent->collection);
  }
  else {
    lc = nullptr;
  }

  /* Don't activate excluded or hidden collections to prevent creating objects in a hidden
   * collection from the UI */
  if (lc && layer_collection_hidden(view_layer, lc)) {
    return BKE_layer_collection_activate_parent(view_layer, lc);
  }

  if (!lc) {
    lc = view_layer->layer_collections.first();
  }

  view_layer->active_collection = lc;
  return lc;
}

LayerCollection *BKE_layer_collection_get_active_editable(ViewLayer *view_layer)
{
  LayerCollection *lc = BKE_layer_collection_get_active(view_layer);
  while (!ID_IS_EDITABLE(lc->collection)) {
    LayerCollection *parent_lc = BKE_layer_collection_activate_parent(view_layer, lc);
    if (parent_lc == lc) {
      break;
    }
    lc = parent_lc;
  }
  return lc;
}

/**
 * Recursively get the count of collections
 */
static int collection_count(const ListBaseT<LayerCollection> *lb)
{
  int i = 0;
  for (const LayerCollection &lc : *lb) {
    i += collection_count(&lc.layer_collections) + 1;
  }
  return i;
}

int BKE_layer_collection_count(const ViewLayer *view_layer)
{
  return collection_count(&view_layer->layer_collections);
}

/**
 * Recursively get the index for a given collection
 */
static int index_from_collection(ListBaseT<LayerCollection> *lb, const LayerCollection *lc, int *i)
{
  for (LayerCollection &lcol : *lb) {
    if (&lcol == lc) {
      return *i;
    }

    (*i)++;
  }

  for (LayerCollection &lcol : *lb) {
    int i_nested = index_from_collection(&lcol.layer_collections, lc, i);
    if (i_nested != -1) {
      return i_nested;
    }
  }
  return -1;
}

int BKE_layer_collection_findindex(ViewLayer *view_layer, const LayerCollection *lc)
{
  int i = 0;
  return index_from_collection(&view_layer->layer_collections, lc, &i);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Syncing
 *
 * The layer collection tree mirrors the scene collection tree. Whenever that
 * changes we need to synchronize them so that there is a corresponding layer
 * collection for each collection. Note that the scene collection tree can
 * contain link or override collections, and so this is also called on .blend
 * file load to ensure any new or removed collections are synced.
 *
 * The view layer also contains a list of bases for each object that exists
 * in at least one layer collection. That list is also synchronized here, and
 * stores state like selection.
 *
 * This API allows to temporarily forbid resync of LayerCollections.
 *
 * This can greatly improve performances in cases where those functions get
 * called a lot (e.g. during massive remappings of IDs).
 *
 * Usage of these should be done very carefully though. In particular, calling
 * code must ensures it resync LayerCollections before any UI/Event loop
 * handling can happen.
 *
 * \warning This is not threadsafe at all, only use from main thread.
 *
 * \note It is probably needed to use #BKE_main_collection_sync_remap instead
 *       of just #BKE_main_collection_sync after disabling LayerCollection resync,
 *       unless it is absolutely certain that no ID remapping (or any other process
 *       that may invalidate the caches) will happen while it is disabled.
 *
 * \note This is a quick and safe band-aid around the long-known issue
 *       regarding this resync process.
 *       Proper fix would be to make resync itself lazy, i.e. only happen
 *       when actually needed.
 *       See also #73411.
 * \{ */

/* Maximum allowed levels of re-entrant calls to #BKE_layer_collection_resync_forbid. */
[[maybe_unused]] static constexpr int no_resync_recurse_max = 16 * 256;

void BKE_layer_collection_resync_forbid(Main &bmain)
{
  BLI_assert(bmain.no_resync >= 0);
  BLI_assert(bmain.no_resync < no_resync_recurse_max - 1);
  bmain.no_resync++;
}

void BKE_layer_collection_resync_allow(Main &bmain)
{
  BLI_assert(bmain.no_resync > 0);
  BLI_assert(bmain.no_resync < no_resync_recurse_max);
  bmain.no_resync--;
}
