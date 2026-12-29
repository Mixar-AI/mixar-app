/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

/* Allow using deprecated functionality for .blend file I/O. */
#define DNA_DEPRECATED_ALLOW

#include <atomic>
#include <cstring>

#include "CLG_log.h"

#include "BLI_listbase.hh"
#include "BLI_mempool.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BLI_string_utils.hh"
#include "BLI_threads.hh"
#include "BLT_translation.hh"

#include "BKE_animsys.hh"
#include "BKE_collection.hh"
#include "BKE_freestyle.h"
#include "BKE_idprop.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_node.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_runtime.hh"
#include "BKE_object.hh"

#include "DNA_ID.h"
#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_space_types.h"
#include "DNA_view3d_types.h"
#include "DNA_windowmanager_types.h"
#include "DNA_world_types.h"

#include "RNA_path.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_debug.hh"
#include "DEG_depsgraph_query.hh"

#include "SEQ_relations.hh"

#include "DRW_engine.hh"

#include "RE_engine.h"

#include "MEM_guardedalloc.h"

#include "BLO_read_write.hh"

namespace blender {

static CLG_LogRef LOG = {"object.layer"};

/* Set of flags which are dependent on a collection settings. */
static const eBase_Flag g_base_collection_flags = (BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT |
                                                   BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT |
                                                   BASE_SELECTABLE | BASE_ENABLED_VIEWPORT |
                                                   BASE_ENABLED_RENDER | BASE_HOLDOUT |
                                                   BASE_INDIRECT_ONLY);

/* prototype */
static void object_bases_iterator_next(BLI_Iterator *iter, const int flag);

/* -------------------------------------------------------------------- */
/** \name Layer Collections and Bases
 * \{ */

static LayerCollection *layer_collection_add(ListBaseT<LayerCollection> *lb_parent,
                                             Collection *collection)
{
  LayerCollection *lc = MEM_new<LayerCollection>("Collection Base");
  lc->collection = collection;
  lc->local_collections_bits = ~0;
  BLI_addtail(lb_parent, lc);

  return lc;
}

static void layer_collection_free(ViewLayer *view_layer, LayerCollection *lc)
{
  if (lc == view_layer->active_collection) {
    view_layer->active_collection = nullptr;
  }

  for (LayerCollection &nlc : lc->layer_collections.items_mutable()) {
    layer_collection_free(view_layer, &nlc);
    MEM_delete(&nlc);
  }
  lc->layer_collections.clear_no_delete();
}

static Base *object_base_new(Object *ob)
{
  Base *base = MEM_new<Base>("Object Base");
  base->object = ob;
  base->local_view_bits = ~0;
  if (ob->base_flag & BASE_SELECTED) {
    base->flag |= BASE_SELECTED;
  }
  return base;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name View Layer
 * \{ */

/* RenderLayer */

ViewLayer *BKE_view_layer_default_view(const Scene *scene)
{
  for (ViewLayer &view_layer : scene->view_layers) {
    if (!(view_layer.flag & VIEW_LAYER_RENDER)) {
      return &view_layer;
    }
  }

  BLI_assert(scene->view_layers.first());
  return scene->view_layers.first();
}

ViewLayer *BKE_view_layer_default_render(const Scene *scene)
{
  for (ViewLayer &view_layer : scene->view_layers) {
    if (view_layer.flag & VIEW_LAYER_RENDER) {
      return &view_layer;
    }
  }

  BLI_assert(scene->view_layers.first());
  return scene->view_layers.first();
}

ViewLayer *BKE_view_layer_find(const Scene *scene, const char *layer_name)
{
  for (ViewLayer &view_layer : scene->view_layers) {
    if (STREQ(view_layer.name, layer_name)) {
      return &view_layer;
    }
  }

  return nullptr;
}

ViewLayer *BKE_view_layer_context_active_PLACEHOLDER(const Scene *scene)
{
  BLI_assert(scene->view_layers.first());
  return scene->view_layers.first();
}

static ViewLayer *view_layer_add(const char *name)
{
  if (!name) {
    name = DATA_("ViewLayer");
  }

  ViewLayer *view_layer = MEM_new<ViewLayer>("View Layer");
  view_layer->runtime = MEM_new<ViewLayerRuntime>("View Layer Runtime");
  STRNCPY_UTF8(view_layer->name, name);

  BKE_freestyle_config_init(&view_layer->freestyle_config);

  return view_layer;
}

static void layer_collection_exclude_all(LayerCollection *layer_collection)
{
  LayerCollection *sub_collection = layer_collection->layer_collections.first();
  for (; sub_collection != nullptr; sub_collection = sub_collection->next) {
    sub_collection->flag |= LAYER_COLLECTION_EXCLUDE;
    layer_collection_exclude_all(sub_collection);
  }
}

ViewLayer *BKE_view_layer_add(const Main *bmain,
                              Scene *scene,
                              const char *name,
                              ViewLayer *view_layer_source,
                              const int type)
{
  BLI_assert_msg(bmain || type != VIEWLAYER_ADD_EMPTY,
                 "A valid Main is required with `VIEWLAYER_ADD_EMPTY` type of process");

  ViewLayer *view_layer_new;

  if (view_layer_source) {
    name = view_layer_source->name;
  }

  switch (type) {
    default:
    case VIEWLAYER_ADD_NEW: {
      view_layer_new = view_layer_add(name);
      BLI_addtail(&scene->view_layers, view_layer_new);
      if (bmain) {
        BKE_layer_collection_sync(*bmain, scene, view_layer_new);
      }
      else {
        BKE_view_layer_need_resync_tag(view_layer_new);
      }
      break;
    }
    case VIEWLAYER_ADD_COPY: {
      /* Allocate and copy view layer data */
      view_layer_new = MEM_new<ViewLayer>("View Layer");
      *view_layer_new = *view_layer_source;
      BKE_view_layer_copy_data(scene, scene, view_layer_new, view_layer_source, 0);
      BLI_addtail(&scene->view_layers, view_layer_new);

      STRNCPY_UTF8(view_layer_new->name, name);
      break;
    }
    case VIEWLAYER_ADD_EMPTY: {
      view_layer_new = view_layer_add(name);
      BLI_addtail(&scene->view_layers, view_layer_new);

      /* Initialize layer-collections. */
      BKE_layer_collection_sync(*bmain, scene, view_layer_new);
      layer_collection_exclude_all(view_layer_new->layer_collections.first());

      /* Update collections after changing visibility */
      BKE_layer_collection_sync(*bmain, scene, view_layer_new);
      break;
    }
  }

  /* unique name */
  BLI_uniquename(&scene->view_layers,
                 view_layer_new,
                 DATA_("ViewLayer"),
                 '_',
                 offsetof(ViewLayer, name),
                 sizeof(view_layer_new->name));

  return view_layer_new;
}

void BKE_view_layer_free(ViewLayer *view_layer)
{
  BKE_view_layer_free_ex(view_layer, true);
}

void BKE_view_layer_free_ex(ViewLayer *view_layer, const bool do_id_user)
{
  BKE_view_layer_free_object_content(view_layer);

  view_layer->aovs.free_no_destruct();
  view_layer->active_aov = nullptr;
  view_layer->lightgroups.free_no_destruct();
  view_layer->active_lightgroup = nullptr;

  /* Cannot use MEM_SAFE_DELETE, as #SceneStats type is only forward-declared in
   * `DNA_layer_types.h`
   */
  if (view_layer->stats) {
    MEM_delete_void(static_cast<void *>(view_layer->stats));
    view_layer->stats = nullptr;
  }

  BKE_freestyle_config_free(&view_layer->freestyle_config, do_id_user);

  if (view_layer->id_properties) {
    IDP_FreeProperty_ex(view_layer->id_properties, do_id_user);
  }
  if (view_layer->system_properties) {
    IDP_FreeProperty_ex(view_layer->system_properties, do_id_user);
  }

  MEM_delete(view_layer->runtime);
  MEM_delete(view_layer);
}

void BKE_view_layer_free_object_content(ViewLayer *view_layer)
{
  view_layer->basact = nullptr;

  view_layer->object_bases.free_no_destruct();

  MEM_SAFE_DELETE(view_layer->runtime->object_bases_hash);

  for (LayerCollection &lc : view_layer->layer_collections.items_mutable()) {
    layer_collection_free(view_layer, &lc);
    MEM_delete(&lc);
  }
  view_layer->layer_collections.clear_no_delete();
}

void BKE_view_layer_selected_objects_tag(const Main &bmain,
                                         const Scene *scene,
                                         ViewLayer *view_layer,
                                         const eObject_Flag tag)
{
  BKE_view_layer_synced_ensure(bmain, scene, view_layer);
  for (Base &base : *BKE_view_layer_object_bases_get(view_layer)) {
    if ((base.flag & BASE_SELECTED) != 0) {
      base.object->flag |= tag;
    }
    else {
      base.object->flag &= ~tag;
    }
  }
}

static bool find_scene_collection_in_scene_collections(ListBaseT<LayerCollection> *lb,
                                                       const LayerCollection *lc)
{
  for (LayerCollection &lcn : *lb) {
    if (&lcn == lc) {
      return true;
    }
    if (find_scene_collection_in_scene_collections(&lcn.layer_collections, lc)) {
      return true;
    }
  }
  return false;
}

Object *BKE_view_layer_camera_find(const Main &bmain, const Scene *scene, ViewLayer *view_layer)
{
  BKE_view_layer_synced_ensure(bmain, scene, view_layer);
  for (Base &base : *BKE_view_layer_object_bases_get(view_layer)) {
    if (base.object->type == OB_CAMERA) {
      return base.object;
    }
  }

  return nullptr;
}

ViewLayer *BKE_view_layer_find_from_collection(const Scene *scene, LayerCollection *lc)
{
  for (ViewLayer &view_layer : scene->view_layers) {
    if (find_scene_collection_in_scene_collections(&view_layer.layer_collections, lc)) {
      return &view_layer;
    }
  }

  return nullptr;
}

/* Base */

static void view_layer_bases_hash_create(ViewLayer *view_layer, const bool do_base_duplicates_fix)
{
  static Mutex hash_lock;

  if (view_layer->runtime->object_bases_hash == nullptr) {
    std::scoped_lock lock(hash_lock);

    if (view_layer->runtime->object_bases_hash == nullptr) {
      ObjectBasesMap *hash = MEM_new<ObjectBasesMap>(__func__);

      for (Base &base : view_layer->object_bases.items_mutable()) {
        if (base.object) {
          if (!hash->add(base.object, &base)) {
            /* The same object has several bases.
             *
             * In normal cases this is a serious bug, but this is a common situation when remapping
             * an object into another one already present in the same View Layer. While ideally we
             * would process this case separately, for performances reasons it makes more sense to
             * tackle it here. */
            if (do_base_duplicates_fix) {
              if (view_layer->basact == &base) {
                view_layer->basact = nullptr;
              }
              BLI_freelinkN(&view_layer->object_bases, &base);
            }
            else {
              CLOG_FATAL(
                  &LOG,
                  "Object '%s' has more than one entry in view layer's object bases listbase",
                  base.object->id.name + 2);
            }
          }
        }
      }

      /* Assign pointer only after hash is complete. */
      view_layer->runtime->object_bases_hash = hash;
    }
  }
}

Base *BKE_view_layer_base_find(ViewLayer *view_layer, Object *ob)
{
  BLI_assert_msg((view_layer->flag & VIEW_LAYER_OUT_OF_SYNC) == 0,
                 "View layer out of sync, invoke BKE_view_layer_synced_ensure.");
  if (!view_layer->runtime->object_bases_hash) {
    view_layer_bases_hash_create(view_layer, false);
  }

  return view_layer->runtime->object_bases_hash->lookup_default(ob, nullptr);
}

void BKE_view_layer_base_deselect_all(const Main &bmain, const Scene *scene, ViewLayer *view_layer)
{
  BLI_assert(scene);
  BLI_assert(view_layer);

  BKE_view_layer_synced_ensure(bmain, scene, view_layer);
  for (Base &base : *BKE_view_layer_object_bases_get(view_layer)) {
    base.flag &= ~BASE_SELECTED;
  }
}

void BKE_view_layer_base_select_and_set_active(ViewLayer *view_layer, Base *selbase)
{
  view_layer->basact = selbase;
  if ((selbase->flag & BASE_SELECTABLE) != 0) {
    selbase->flag |= BASE_SELECTED;
  }
}

/** \} */

/* Split at upstream section boundaries. */
#include "layer_copy.inc"
#include "layer_resync.inc"
#include "layer_sync.inc"
#include "layer_visibility.inc"
#include "layer_iterators.inc"
#include "layer_io.inc"
