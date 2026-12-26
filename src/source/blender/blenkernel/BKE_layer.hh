/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 */

#include <atomic>

#include "BLI_cache_mutex.hh"
#include "BLI_vector.hh"

#include "BKE_collection.hh"

#include "DNA_layer_types.h"
#include "DNA_listBase.h"
#include "DNA_object_enums.h"

namespace blender {

struct Base;
struct BlendDataReader;
struct BlendLibReader;
struct BlendWriter;
struct Collection;
struct Depsgraph;
struct LayerCollection;
struct Main;
struct Object;
struct RenderEngine;
struct Scene;
struct View3D;
struct ViewLayer;

/* The modal inspection worker consumes layers synchronized before dispatch.
 * Never suppress sync on the UI thread or in a different Main. */
class ScopedInspectionRender {
  inline static thread_local const Main *owner_ = nullptr;
  const Main *previous_;

 public:
  explicit ScopedInspectionRender(const Main *owner) : previous_(owner_)
  {
    owner_ = owner;
  }
  ~ScopedInspectionRender()
  {
    owner_ = previous_;
  }
  ScopedInspectionRender(const ScopedInspectionRender &) = delete;
  ScopedInspectionRender &operator=(const ScopedInspectionRender &) = delete;

  static bool owns(const Main *main)
  {
    return owner_ && owner_ == main;
  }
};

enum eObject_Flag : short;
enum ObjectType : short;

enum eViewLayerCopyMethod {
  VIEWLAYER_ADD_NEW = 0,
  VIEWLAYER_ADD_EMPTY = 1,
  VIEWLAYER_ADD_COPY = 2,
};

struct ViewLayerRuntime {
  /* A dispatched inspection and its evaluated copies retain the captured bases. */
  bool inspection_frozen = false;
  Vector<Base *> object_bases_array;
  /* MIXAR sparse evaluation begin. Track resync even if another consumer already
   * repopulated the array. The owning view-layer runtime has the same lifetime. */
  struct BaseArrayMutex : CacheMutex {
    /* A freshly allocated runtime may reuse the previous runtime's address. */
    static uint64_t next_generation()
    {
      static std::atomic<uint64_t> serial{0};
      return serial.fetch_add(1, std::memory_order_relaxed);
    }
    std::atomic<uint64_t> generation{next_generation()};
    void tag_dirty()
    {
      generation.store(next_generation(), std::memory_order_relaxed);
      CacheMutex::tag_dirty();
    }
  } object_bases_array_mutex;
  /* MIXAR sparse evaluation end */

  ObjectBasesMap *object_bases_hash = nullptr;
};

/**
 * Returns the default view layer to view in work-spaces if there is
 * none linked to the workspace yet.
 */
ViewLayer *BKE_view_layer_default_view(const Scene *scene);
/**
 * Returns the default view layer to render if we need to render just one.
 */
ViewLayer *BKE_view_layer_default_render(const Scene *scene);
/**
 * Returns view layer with matching name, or NULL if not found.
 */
ViewLayer *BKE_view_layer_find(const Scene *scene, const char *layer_name);
/**
 * Add a new view layer by default, a view layer has the master collection.
 *
 * \param bmain: Main data-base containing the affect scene. May be null, in which case no
 * view-layer/collection re-synchronize will happen.
 */
ViewLayer *BKE_view_layer_add(
    const Main *bmain, Scene *scene, const char *name, ViewLayer *view_layer_source, int type);

/* DEPRECATED */
/**
 * This is a placeholder to know which areas of the code need to be addressed
 * for the Workspace changes. Never use this, you should typically get the
 * active layer from the context or window.
 */
ViewLayer *BKE_view_layer_context_active_PLACEHOLDER(const Scene *scene);

void BKE_view_layer_free(ViewLayer *view_layer);
/**
 * Free (or release) any data used by this #ViewLayer.
 */
void BKE_view_layer_free_ex(ViewLayer *view_layer, bool do_id_user);

/**
 * Free the bases of this #ViewLayer, and what they reference.
 * This includes `baseact`, `object_bases`, `object_bases_hash`, and `layer_collections`.
 */
void BKE_view_layer_free_object_content(ViewLayer *view_layer);

/**
 * Tag all the selected objects of a render-layer.
 */
void BKE_view_layer_selected_objects_tag(const Main &bmain,
                                         const Scene *scene,
                                         ViewLayer *view_layer,
                                         eObject_Flag tag);

/**
 * Fallback for when a Scene has no camera to use.
 *
 * \param view_layer: in general you want to use the same #ViewLayer that is used for depsgraph.
 * If rendering you pass the scene active layer, when viewing in the viewport
 * you want to get #ViewLayer from context.
 */
Object *BKE_view_layer_camera_find(const Main &bmain, const Scene *scene, ViewLayer *view_layer);
/**
 * Find the #ViewLayer a #LayerCollection belongs to.
 */
ViewLayer *BKE_view_layer_find_from_collection(const Scene *scene, LayerCollection *lc);
Base *BKE_view_layer_base_find(ViewLayer *view_layer, Object *ob);
void BKE_view_layer_base_deselect_all(const Main &bmain,
                                      const Scene *scene,
                                      ViewLayer *view_layer);

void BKE_view_layer_base_select_and_set_active(ViewLayer *view_layer, Base *selbase);

/**
 * Only copy internal data of #ViewLayer from source to already allocated/initialized destination.
 *
 * \param flag: Copying options (see BKE_lib_id.hh's LIB_ID_COPY_... flags for more).
 */
void BKE_view_layer_copy_data(Scene *scene_dst,
                              const Scene *scene_src,
                              ViewLayer *view_layer_dst,
                              const ViewLayer *view_layer_src,
                              int flag);

void BKE_view_layer_rename(Main *bmain, Scene *scene, ViewLayer *view_layer, const char *newname);

/**
 * Get the active collection
 */
LayerCollection *BKE_layer_collection_get_active(ViewLayer *view_layer);
/**
 * Activate collection
 */
bool BKE_layer_collection_activate(ViewLayer *view_layer, LayerCollection *lc);
/**
 * Activate first parent collection.
 */
LayerCollection *BKE_layer_collection_activate_parent(ViewLayer *view_layer, LayerCollection *lc);

/**
 * Get the active collection if it is editable, or activate and return its first editable parent.
 */
LayerCollection *BKE_layer_collection_get_active_editable(ViewLayer *view_layer);

/**
 * Get the total number of collections (including all the nested collections)
 */
int BKE_layer_collection_count(const ViewLayer *view_layer);

/**
 * Get the collection for a given index.
 */
LayerCollection *BKE_layer_collection_from_index(ViewLayer *view_layer, int index);
/**
 * \return -1 if not found.
 */
int BKE_layer_collection_findindex(ViewLayer *view_layer, const LayerCollection *lc);

void BKE_layer_collection_resync_forbid(Main &bmain);
void BKE_layer_collection_resync_allow(Main &bmain);

/**
 * Helper to fix older pre-2.80 blend-files.
 *
 * Ensures the given `view_layer` as a valid first-level layer collection, i.e. a single one
 * matching the scene's master collection. This is a requirement for `BKE_layer_collection_sync`.
 */
void BKE_layer_collection_doversion_2_80(const Scene *scene, ViewLayer *view_layer);

/**
 * Tag all viewlayers of all the scenes of the given `main` as being #VIEW_LAYER_OUT_OF_SYNC.
 *
 * Also directly update all local viewlayers (used in 3DView in local mode).
 *
 * \return `true` if all viewlayers were successfully tagged (or resynced for the local ones),
 * `false` otherwise. See also #BKE_layer_collection_sync.
 */
bool BKE_main_collection_sync(const Main *bmain);
/** Same as for #BKE_main_collection_sync, but for a single scene only. */
bool BKE_scene_collection_sync(const Main &bmain, const Scene *scene);
/**
 * Similar to #BKE_main_collection_sync, but does additional cache cleanups and depsgraph tagging,
 * required after remapping objects/collections ID pointers.
 *
 * \return `true` if all viewlayers were successfully tagged (or resynced for the local ones),
 * `false` otherwise. See also #BKE_layer_collection_sync.
 */
bool BKE_main_collection_sync_remap(const Main *bmain);
/**
 * Update view layer collection tree from collections used in the scene.
 * This is used when collections are removed or added, both while editing
 * and on file loaded in case linked data changed or went missing.
 *
 * \warning Calling this function directly should almost never be necessary, and should be avoided
 * at all costs. It is utterly unsafe in multi-threaded context, among other risks. The typical
 * process is to tag view layers for updates with #BKE_view_layer_need_resync_tag (or the more
 * general #BKE_scene_collection_sync/#BKE_main_collection_sync), and only ensure the layers are
 * up-to-date when actually needed, using #BKE_view_layer_synced_ensure and related API.
 *
 * \return `true` if the viewlayer was successfully resynced (or already in sync), `false` if a
 * resync was needed but could not be performed (e.g. because resync is locked by one or more calls
 * to #BKE_layer_collection_resync_forbid).
 */
bool BKE_layer_collection_sync(const Main &bmain, const Scene *scene, ViewLayer *view_layer);
/**
 * Sync the local visibility of collections & objects, for the given 3D Viewport in 'local' view
 * mode.
 *
 * \return `true` if the local viewport info were successfully resynced, `false` otherwise. See
 * also #BKE_layer_collection_sync.
 */
bool BKE_layer_collection_local_sync(const Main &bmain,
                                     const Scene *scene,
                                     ViewLayer *view_layer,
                                     const View3D *v3d);
/**
 * Sync the local visibility of collections & objects, for all 3D Viewports in 'local' view mode.
 *
 * \return `true` if all local info were successfully resynced, `false` otherwise. See also
 * #BKE_layer_collection_sync.
 */
bool BKE_layer_collection_local_sync_all(const Main *bmain);

/**
 * Return the first matching #LayerCollection in the #ViewLayer for the Collection.
 */
LayerCollection *BKE_layer_collection_first_from_scene_collection(const ViewLayer *view_layer,
                                                                  const Collection *collection);
/**
 * See if view layer has the scene collection linked directly, or indirectly (nested).
 */
bool BKE_view_layer_has_collection(const ViewLayer *view_layer, const Collection *collection);
/**
 * See if the object is in any of the scene layers of the scene.
 */
bool BKE_scene_has_object(const Main &bmain, Scene *scene, Object *ob);

/* Selection and hiding. */

/**
 * Select all the objects of this layer collection
 *
 * It also select the objects that are in nested collections.
 * \note Recursive.
 */
bool BKE_layer_collection_objects_select(const Main &bmain,
                                         const Scene *scene,
                                         ViewLayer *view_layer,
                                         LayerCollection *lc,
                                         bool deselect);
bool BKE_layer_collection_has_selected_objects(const Main &bmain,
                                               const Scene *scene,
                                               ViewLayer *view_layer,
                                               LayerCollection *lc);
bool BKE_layer_collection_has_layer_collection(LayerCollection *lc_parent,
                                               LayerCollection *lc_child);

/**
 * Update after toggling visibility of an object base.
 */
void BKE_base_set_visible(
    const Main &bmain, Scene *scene, ViewLayer *view_layer, Base *base, bool extend);
bool BKE_base_is_visible(const View3D *v3d, const Base *base);
bool BKE_object_is_visible_in_viewport(const View3D *v3d, const Object *ob);
/**
 * A version of #BKE_object_is_visible_in_viewport which checks the object type visibility
 * against `ob_type` instead of `ob->type`, for the temporary object of a dupli
 * whose type comes from its data rather than the object it instances.
 */
bool BKE_object_is_visible_in_viewport_ex(const View3D *v3d, const Object *ob, ObjectType ob_type);
/**
 * Isolate the collection - hide all other collections but this one.
 * Make sure to show all the direct parents and all children of the layer collection as well.
 * When extending we simply show the collections and its direct family.
 *
 * If the collection or any of its parents is disabled, make it enabled.
 * Don't change the children disable state though.
 */
void BKE_layer_collection_isolate_global(Scene *scene,
                                         ViewLayer *view_layer,
                                         LayerCollection *lc,
                                         bool extend);
/**
 * Isolate the collection locally
 *
 * Same as #BKE_layer_collection_isolate_local but for a viewport
 */
void BKE_layer_collection_isolate_local(const Main &bmain,
                                        const Scene *scene,
                                        ViewLayer *view_layer,
                                        const View3D *v3d,
                                        LayerCollection *lc,
                                        bool extend);
/**
 * Hide/show all the elements of a collection.
 * Don't change the collection children enable/disable state,
 * but it may change it for the collection itself.
 */
void BKE_layer_collection_set_visible(const Main &bmain,
                                      const Scene *scene,
                                      ViewLayer *view_layer,
                                      LayerCollection *lc,
                                      bool visible,
                                      bool hierarchy);
void BKE_layer_collection_set_flag(LayerCollection *lc, eLayerCollection_Flag flag, bool value);

/* Evaluation. */

/**
 * Applies object's restrict flags on top of flags coming from the collection
 * and stores those in `base->flag`. #BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT ignores viewport
 * flags visibility (i.e., restriction and local collection).
 */
void BKE_base_eval_flags(Base *base);

void BKE_layer_eval_view_layer_indexed(Depsgraph *depsgraph, Scene *scene, int view_layer_index);

/* .blend file I/O */

void BKE_view_layer_blend_write(BlendWriter *writer, const Scene *scene, ViewLayer *view_layer);
void BKE_view_layer_blend_read_data(BlendDataReader *reader, ViewLayer *view_layer);
void BKE_view_layer_blend_read_after_liblink(BlendLibReader *reader,
                                             ID *self_id,
                                             ViewLayer *view_layer);

/* iterators */

struct ObjectsVisibleIteratorData {
  /** Can be null, in this case all scene objects are iterated over. */
  ViewLayer *view_layer;
  /** Can be null, in this case local-view & view settings are ignored. */
  const View3D *v3d;
};

void BKE_view_layer_selected_objects_iterator_begin(BLI_Iterator *iter, void *data_in);
void BKE_view_layer_selected_objects_iterator_next(BLI_Iterator *iter);
void BKE_view_layer_selected_objects_iterator_end(BLI_Iterator *iter);

void BKE_view_layer_visible_objects_iterator_begin(BLI_Iterator *iter, void *data_in);
void BKE_view_layer_visible_objects_iterator_next(BLI_Iterator *iter);
void BKE_view_layer_visible_objects_iterator_end(BLI_Iterator *iter);

void BKE_view_layer_selected_editable_objects_iterator_begin(BLI_Iterator *iter, void *data_in);
void BKE_view_layer_selected_editable_objects_iterator_next(BLI_Iterator *iter);
void BKE_view_layer_selected_editable_objects_iterator_end(BLI_Iterator *iter);


/* MIXAR sparse evaluation begin. Upstream split at declaration boundaries. */
#include "BKE_layer_01.inc"
/* MIXAR sparse evaluation end */
