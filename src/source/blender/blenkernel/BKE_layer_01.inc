/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

struct ObjectsInModeIteratorData {
  int object_mode;
  int object_type;
  ViewLayer *view_layer;
  const View3D *v3d;
  Base *base_active;
};

void BKE_view_layer_bases_in_mode_iterator_begin(BLI_Iterator *iter, void *data_in);
void BKE_view_layer_bases_in_mode_iterator_next(BLI_Iterator *iter);
void BKE_view_layer_bases_in_mode_iterator_end(BLI_Iterator *iter);

void BKE_view_layer_selected_bases_iterator_begin(BLI_Iterator *iter, void *data_in);
void BKE_view_layer_selected_bases_iterator_next(BLI_Iterator *iter);
void BKE_view_layer_selected_bases_iterator_end(BLI_Iterator *iter);

void BKE_view_layer_visible_bases_iterator_begin(BLI_Iterator *iter, void *data_in);
void BKE_view_layer_visible_bases_iterator_next(BLI_Iterator *iter);
void BKE_view_layer_visible_bases_iterator_end(BLI_Iterator *iter);

#define FOREACH_SELECTED_OBJECT_BEGIN(_view_layer, _v3d, _instance) \
  { \
    ObjectsVisibleIteratorData data_ = {NULL}; \
    data_.view_layer = _view_layer; \
    data_.v3d = _v3d; \
    ITER_BEGIN (BKE_view_layer_selected_objects_iterator_begin, \
                BKE_view_layer_selected_objects_iterator_next, \
                BKE_view_layer_selected_objects_iterator_end, \
                &data_, \
                Object *, \
                _instance)

#define FOREACH_SELECTED_OBJECT_END \
  ITER_END; \
  } \
  ((void)0)

#define FOREACH_SELECTED_EDITABLE_OBJECT_BEGIN(_view_layer, _v3d, _instance) \
  { \
    ObjectsVisibleIteratorData data_ = {NULL}; \
    data_.view_layer = _view_layer; \
    data_.v3d = _v3d; \
    ITER_BEGIN (BKE_view_layer_selected_editable_objects_iterator_begin, \
                BKE_view_layer_selected_editable_objects_iterator_next, \
                BKE_view_layer_selected_editable_objects_iterator_end, \
                &data_, \
                Object *, \
                _instance)

#define FOREACH_SELECTED_EDITABLE_OBJECT_END \
  ITER_END; \
  } \
  ((void)0)

#define FOREACH_VISIBLE_OBJECT_BEGIN(_view_layer, _v3d, _instance) \
  { \
    ObjectsVisibleIteratorData data_ = {NULL}; \
    data_.view_layer = _view_layer; \
    data_.v3d = _v3d; \
    ITER_BEGIN (BKE_view_layer_visible_objects_iterator_begin, \
                BKE_view_layer_visible_objects_iterator_next, \
                BKE_view_layer_visible_objects_iterator_end, \
                &data_, \
                Object *, \
                _instance)

#define FOREACH_VISIBLE_OBJECT_END \
  ITER_END; \
  } \
  ((void)0)

/**
 * This function exists to avoid `-Wnonnull-compare` warnings in macros that accept
 * a potentially-null Main pointer.
 */
void _BKE_view_layer_synced_ensure_or_assert(const Main *bmain,
                                             const Scene *scene,
                                             ViewLayer *view_layer);

/**
 * \param _bmain: a pointer to Main, may be null, in which case the view layer is assumed in sync.
 */
#define FOREACH_BASE_IN_MODE_BEGIN( \
    _bmain, _scene, _view_layer, _v3d, _object_type, _object_mode, _instance) \
  { \
    ObjectsInModeIteratorData data_; \
    memset(&data_, 0, sizeof(data_)); \
    data_.object_mode = _object_mode; \
    data_.object_type = _object_type; \
    data_.view_layer = _view_layer; \
    data_.v3d = _v3d; \
    _BKE_view_layer_synced_ensure_or_assert(_bmain, _scene, _view_layer); \
    data_.base_active = BKE_view_layer_active_base_get(_view_layer); \
    ITER_BEGIN (BKE_view_layer_bases_in_mode_iterator_begin, \
                BKE_view_layer_bases_in_mode_iterator_next, \
                BKE_view_layer_bases_in_mode_iterator_end, \
                &data_, \
                Base *, \
                _instance)

#define FOREACH_BASE_IN_MODE_END \
  ITER_END; \
  } \
  ((void)0)

/**
 * \param _bmain: a pointer to Main, may be null, in which case the view layer is assumed in sync.
 */
#define FOREACH_BASE_IN_EDIT_MODE_BEGIN(_bmain, _scene, _view_layer, _v3d, _instance) \
  FOREACH_BASE_IN_MODE_BEGIN ((_bmain), _scene, _view_layer, _v3d, -1, OB_MODE_EDIT, _instance)

#define FOREACH_BASE_IN_EDIT_MODE_END FOREACH_BASE_IN_MODE_END

/**
 * \param _bmain: a pointer to Main, may be null, in which case the view layer is assumed in sync.
 */
#define FOREACH_OBJECT_IN_MODE_BEGIN( \
    _bmain, _scene, _view_layer, _v3d, _object_type, _object_mode, _instance) \
  FOREACH_BASE_IN_MODE_BEGIN ( \
      (_bmain), _scene, _view_layer, _v3d, _object_type, _object_mode, _base) \
  { \
    Object *_instance = _base->object;

#define FOREACH_OBJECT_IN_MODE_END \
  } \
  FOREACH_BASE_IN_MODE_END

/**
 * \param _bmain: a pointer to Main, may be null, in which case the view layer is assumed in sync.
 */
#define FOREACH_OBJECT_IN_EDIT_MODE_BEGIN(_bmain, _scene, _view_layer, _v3d, _instance) \
  FOREACH_BASE_IN_EDIT_MODE_BEGIN ((_bmain), _scene, _view_layer, _v3d, _base) { \
    Object *_instance = _base->object;

#define FOREACH_OBJECT_IN_EDIT_MODE_END \
  } \
  FOREACH_BASE_IN_EDIT_MODE_END

#define FOREACH_SELECTED_BASE_BEGIN(view_layer, _instance) \
  ITER_BEGIN (BKE_view_layer_selected_bases_iterator_begin, \
              BKE_view_layer_selected_bases_iterator_next, \
              BKE_view_layer_selected_bases_iterator_end, \
              view_layer, \
              Base *, \
              _instance)

#define FOREACH_SELECTED_BASE_END ITER_END

/**
 * \param _bmain: a pointer to Main, may be null, in which case the view layer is assumed in sync.
 */
#define FOREACH_VISIBLE_BASE_BEGIN(_bmain, _scene, _view_layer, _v3d, _instance) \
  { \
    ObjectsVisibleIteratorData data_ = {NULL}; \
    data_.view_layer = _view_layer; \
    data_.v3d = _v3d; \
    _BKE_view_layer_synced_ensure_or_assert(_bmain, _scene, _view_layer); \
    ITER_BEGIN (BKE_view_layer_visible_bases_iterator_begin, \
                BKE_view_layer_visible_bases_iterator_next, \
                BKE_view_layer_visible_bases_iterator_end, \
                &data_, \
                Base *, \
                _instance)

#define FOREACH_VISIBLE_BASE_END \
  ITER_END; \
  } \
  ((void)0)

#define FOREACH_OBJECT_BEGIN(_bmain, _scene, _view_layer, _instance) \
  { \
    Object *_instance; \
    Base *_base; \
    _BKE_view_layer_synced_ensure_or_assert(_bmain, _scene, _view_layer); \
    for (_base = BKE_view_layer_object_bases_get(_view_layer)->first(); _base; \
         _base = _base->next) \
    { \
      _instance = _base->object;

#define FOREACH_OBJECT_END \
  } \
  } \
  ((void)0)

/**
 * \param _bmain: a pointer to Main, may be null, in which case the view layer is assumed in sync.
 */
#define FOREACH_OBJECT_FLAG_BEGIN(_bmain, _scene, _view_layer, _v3d, _flag, _instance) \
  { \
    IteratorBeginCb func_begin; \
    IteratorCb func_next, func_end; \
    void *data_in; \
\
    ObjectsVisibleIteratorData data_select_ = {NULL}; \
    data_select_.view_layer = _view_layer; \
    data_select_.v3d = _v3d; \
\
    SceneObjectsIteratorExData data_flag_ = {NULL}; \
    data_flag_.scene = _scene; \
    data_flag_.bmain = (_bmain); \
    switch ((data_flag_.flag = _flag)) { \
      case SELECT: { \
        func_begin = &BKE_view_layer_selected_objects_iterator_begin; \
        func_next = &BKE_view_layer_selected_objects_iterator_next; \
        func_end = &BKE_view_layer_selected_objects_iterator_end; \
        data_in = &data_select_; \
        break; \
      } \
      case 0: { \
        func_begin = BKE_scene_objects_iterator_begin; \
        func_next = BKE_scene_objects_iterator_next; \
        func_end = BKE_scene_objects_iterator_end; \
        data_in = data_flag_.scene; \
        break; \
      } \
      default: { \
        func_begin = BKE_scene_objects_iterator_begin_ex; \
        func_next = BKE_scene_objects_iterator_next_ex; \
        func_end = BKE_scene_objects_iterator_end_ex; \
        data_in = &data_flag_; \
        break; \
      } \
    } \
    if (data_select_.view_layer) { \
      _BKE_view_layer_synced_ensure_or_assert( \
          data_flag_.bmain, data_flag_.scene, data_select_.view_layer); \
    } \
    ITER_BEGIN (func_begin, func_next, func_end, data_in, Object *, _instance)

#define FOREACH_OBJECT_FLAG_END \
  ITER_END; \
  } \
  ((void)0)

/* `layer_utils.cc` */

struct ObjectsInViewLayerParams {
  uint no_dup_data : 1;

  bool (*filter_fn)(const Object *ob, void *user_data);
  void *filter_userdata;
};

Vector<Object *> BKE_view_layer_array_selected_objects_params(
    ViewLayer *view_layer, const View3D *v3d, const ObjectsInViewLayerParams *params);

/**
 * Use this in rare cases we need to detect a pair of objects (active, selected).
 * This returns the other non-active selected object.
 *
 * Returns NULL with it finds multiple other selected objects
 * as behavior in this case would be random from the user perspective.
 */
Object *BKE_view_layer_non_active_selected_object(const Main &bmain,
                                                  const Scene *scene,
                                                  ViewLayer *view_layer,
                                                  const View3D *v3d);

struct ObjectsInModeParams {
  int object_mode;
  uint no_dup_data : 1;

  bool (*filter_fn)(const Object *ob, void *user_data);
  void *filter_userdata;
};

Vector<Base *> BKE_view_layer_array_from_bases_in_mode_params(const Main &bmain,
                                                              const Scene *scene,
                                                              ViewLayer *view_layer,
                                                              const View3D *v3d,
                                                              const ObjectsInModeParams *params);

Vector<Object *> BKE_view_layer_array_from_objects_in_mode_params(
    const Main &bmain,
    const Scene *scene,
    ViewLayer *view_layer,
    const View3D *v3d,
    const ObjectsInModeParams *params);

bool BKE_view_layer_filter_edit_mesh_has_uvs(const Object *ob, void *user_data);
bool BKE_view_layer_filter_edit_mesh_has_edges(const Object *ob, void *user_data);

/* Utility functions that wrap common arguments (add more as needed). */

Vector<Object *> BKE_view_layer_array_from_objects_in_edit_mode(const Main &bmain,
                                                                const Scene *scene,
                                                                ViewLayer *view_layer,
                                                                const View3D *v3d);
Vector<Base *> BKE_view_layer_array_from_bases_in_edit_mode(const Main &bmain,
                                                            const Scene *scene,
                                                            ViewLayer *view_layer,
                                                            const View3D *v3d);
Vector<Object *> BKE_view_layer_array_from_objects_in_edit_mode_unique_data(const Main &bmain,
                                                                            const Scene *scene,
                                                                            ViewLayer *view_layer,
                                                                            const View3D *v3d);

Vector<Base *> BKE_view_layer_array_from_bases_in_edit_mode_unique_data(const Main &bmain,
                                                                        const Scene *scene,
                                                                        ViewLayer *view_layer,
                                                                        const View3D *v3d);
Vector<Object *> BKE_view_layer_array_from_objects_in_edit_mode_unique_data_with_uvs(
    const Main &bmain, const Scene *scene, ViewLayer *view_layer, const View3D *v3d);
Vector<Object *> BKE_view_layer_array_from_objects_in_mode_unique_data(const Main &bmain,
                                                                       const Scene *scene,
                                                                       ViewLayer *view_layer,
                                                                       const View3D *v3d,
                                                                       eObjectMode mode);
Object *BKE_view_layer_active_object_get(const ViewLayer *view_layer);
Object *BKE_view_layer_edit_object_get(const ViewLayer *view_layer);

ListBaseT<Base> *BKE_view_layer_object_bases_get(ViewLayer *view_layer);
/**
 * Same as the above, but does not assert that the viewlayer is synced.
 *
 * \warning Use with _extreme_ care, as it means the data returned by this call may not be valid.
 */
ListBaseT<Base> *BKE_view_layer_object_bases_unsynced_get(ViewLayer *view_layer);

Base *BKE_view_layer_active_base_get(ViewLayer *view_layer);

LayerCollection *BKE_view_layer_active_collection_get(ViewLayer *view_layer);

/**
 * Tag the given view-layer as being #VIEW_LAYER_OUT_OF_SYNC with the hierarchy of collections and
 * objects it represents.
 *
 * This allows to defer the actual resync process to when up-to-date data is required (see
 * #BKE_view_layer_synced_ensure and related API).
 */
void BKE_view_layer_need_resync_tag(ViewLayer *view_layer);
/** Check whether the given viewlayer is synced or not. */
bool BKE_view_layer_is_synced(const ViewLayer &view_layer);
/**
 * Ensure that the given `scene`'s `view_layer`  is fully in sync with the hierarchy of collections
 * and objects it represents.
 *
 * \return `true` if the viewlayer was successfully resynced, `false` otherwise. See also
 * #BKE_layer_collection_sync.
 */
bool BKE_view_layer_synced_ensure(const Main &bmain, const Scene *scene, ViewLayer *view_layer);
/**
 * \return `true` if all viewlayers were successfully resynced, `false` otherwise. See also
 * #BKE_layer_collection_sync.
 */
bool BKE_scene_view_layers_synced_ensure(const Main &bmain, const Scene *scene);
/**
 * \return `true` if all viewlayers were successfully resynced, `false` otherwise. See also
 * #BKE_layer_collection_sync.
 */
bool BKE_main_view_layers_synced_ensure(const Main *bmain);

ViewLayerAOV *BKE_view_layer_add_aov(ViewLayer *view_layer);
void BKE_view_layer_remove_aov(ViewLayer *view_layer, ViewLayerAOV *aov);
void BKE_view_layer_set_active_aov(ViewLayer *view_layer, ViewLayerAOV *aov);
/**
 * Update the naming and conflicts of the AOVs.
 *
 * Name must be unique between all AOVs.
 * Conflicts with render passes will show a conflict icon. Reason is that switching a render
 * engine or activating a render pass could lead to other conflicts that wouldn't be that clear
 * for the user.
 */
void BKE_view_layer_verify_aov(RenderEngine *engine, Scene *scene, ViewLayer *view_layer);
/**
 * Check if the given view layer has at least one valid AOV.
 */
bool BKE_view_layer_has_valid_aov(ViewLayer *view_layer);
ViewLayer *BKE_view_layer_find_with_aov(Scene *scene, ViewLayerAOV *aov);

ViewLayerLightgroup *BKE_view_layer_add_lightgroup(ViewLayer *view_layer, const char *name);
void BKE_view_layer_remove_lightgroup(ViewLayer *view_layer, ViewLayerLightgroup *lightgroup);
void BKE_view_layer_set_active_lightgroup(ViewLayer *view_layer, ViewLayerLightgroup *lightgroup);
ViewLayer *BKE_view_layer_find_with_lightgroup(Scene *scene, ViewLayerLightgroup *lightgroup);
void BKE_view_layer_rename_lightgroup(Scene *scene,
                                      ViewLayer *view_layer,
                                      ViewLayerLightgroup *lightgroup,
                                      const char *name);

int BKE_lightgroup_membership_get(const LightgroupMembership *lgm, char *name);
int BKE_lightgroup_membership_length(const LightgroupMembership *lgm);
void BKE_lightgroup_membership_set(LightgroupMembership **lgm, const char *name);

}  // namespace blender
