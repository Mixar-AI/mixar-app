/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include "DNA_layer_types.h"

#include "ED_object.hh"
#include "ED_render.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "RNA_define.hh"

#include "rna_internal.hh"

#ifdef RNA_RUNTIME

#  ifdef WITH_PYTHON
#    include "BPY_extern.hh"
#  endif

#  include "DNA_collection_types.h"
#  include "DNA_object_types.h"

#  include "RNA_access.hh"

#  include "BKE_context.hh"
#  include "BKE_global.hh"
#  include "BKE_idprop.hh"
#  include "BKE_layer.hh"
#  include "BKE_main.hh"
#  include "BKE_mesh.hh"
#  include "BKE_node.hh"
#  include "BKE_node_tree_update.hh"
#  include "BKE_scene.hh"

#  include "NOD_composite.hh"

#  include "BLI_listbase.hh"
#  include "BLI_string.hh"

#  include "DEG_depsgraph_build.hh"
#  include "DEG_depsgraph_query.hh"
#  include "DEG_depsgraph_selection.hh"

#  include "RE_engine.h"

/***********************************/

namespace blender {

static PointerRNA rna_ViewLayer_active_layer_collection_get(PointerRNA *ptr)
{
  const Scene *scene = id_cast<const Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  LayerCollection *lc = BKE_view_layer_active_collection_get(view_layer);
  return RNA_pointer_create_with_parent(*ptr, RNA_LayerCollection, lc);
}

static void rna_ViewLayer_active_layer_collection_set(PointerRNA *ptr,
                                                      PointerRNA value,
                                                      ReportList * /*reports*/)
{
  const Scene *scene = id_cast<const Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  LayerCollection *lc = static_cast<LayerCollection *>(value.data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  const int index = BKE_layer_collection_findindex(view_layer, lc);
  if (index != -1) {
    BKE_layer_collection_activate(view_layer, lc);
  }
}

static PointerRNA rna_LayerObjects_active_object_get(PointerRNA *ptr)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  return RNA_id_pointer_create(
      reinterpret_cast<ID *>(BKE_view_layer_active_object_get(view_layer)));
}

/* Drivers can read the active object. Only basact changed, so no base flags need copying. */
static void rna_LayerObjects_active_object_update(
    Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  constexpr unsigned int flags = ID_RECALC_SELECT | ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS;
  DEGBaseChanges changes(ptr->owner_id, static_cast<ViewLayer *>(ptr->data), {}, flags);
  DEG_id_tag_update(ptr->owner_id, flags);
}

static void rna_LayerObjects_active_object_set(PointerRNA *ptr,
                                               PointerRNA value,
                                               ReportList *reports)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  if (value) {
    Object *ob = static_cast<Object *>(value.data);
    /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
     * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
    BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
    Base *basact_test = BKE_view_layer_base_find(view_layer, ob);
    if (basact_test != nullptr) {
      view_layer->basact = basact_test;
    }
    else {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "ViewLayer '%s' does not contain object '%s'",
                  view_layer->name,
                  ob->id.name + 2);
    }
  }
  else {
    view_layer->basact = nullptr;
  }
}

size_t rna_ViewLayer_path_buffer_get(const ViewLayer *view_layer,
                                     char *r_rna_path,
                                     const size_t r_rna_path_maxncpy)
{
  char name_esc[sizeof(view_layer->name) * 2];
  BLI_str_escape(name_esc, view_layer->name, sizeof(name_esc));

  return BLI_snprintf_rlen(r_rna_path, r_rna_path_maxncpy, "view_layers[\"%s\"]", name_esc);
}

static std::optional<std::string> rna_ViewLayer_path(const PointerRNA *ptr)
{
  const ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  char rna_path[sizeof(view_layer->name) * 3];
  rna_ViewLayer_path_buffer_get(view_layer, rna_path, sizeof(rna_path));
  return rna_path;
}

static IDProperty **rna_ViewLayer_idprops(PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  return &view_layer->id_properties;
}

static IDProperty **rna_ViewLayer_system_idprops(PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  return &view_layer->system_properties;
}

static bool rna_LayerCollection_visible_get(LayerCollection *layer_collection, bContext *C)
{
  View3D *v3d = CTX_wm_view3d(C);

  if ((v3d == nullptr) || ((v3d->flag & V3D_LOCAL_COLLECTIONS) == 0)) {
    return (layer_collection->runtime_flag & LAYER_COLLECTION_VISIBLE_VIEW_LAYER) != 0;
  }

  if (v3d->local_collections_uid & layer_collection->local_collections_bits) {
    return (layer_collection->runtime_flag & LAYER_COLLECTION_HIDE_VIEWPORT) == 0;
  }

  return false;
}

static void rna_ViewLayer_update_render_passes(ID *id, Main *bmain)
{
  Scene *scene = id_cast<Scene *>(id);
  BKE_ntree_update_tag_id_changed(bmain, &scene->id);
  BKE_ntree_update(*bmain);

  RenderEngineType *engine_type = RE_engines_find(scene->r.engine);
  if (engine_type->update_render_passes) {
    RenderEngine *engine = RE_engine_create(engine_type);
    if (engine) {
      for (ViewLayer &view_layer : scene->view_layers) {
        BKE_view_layer_verify_aov(engine, scene, &view_layer);
      }
    }
    RE_engine_free(engine);
    engine = nullptr;
  }
}

static PointerRNA rna_ViewLayer_objects_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;

  /* we are actually iterating a ObjectBase list */
  Base *base = reinterpret_cast<Base *>(internal->link);
  return RNA_id_pointer_create(reinterpret_cast<ID *>(base->object));
}

static bool rna_ViewLayer_objects_selected_skip(CollectionPropertyIterator *iter, void * /*data*/)
{
  ListBaseIterator *internal = &iter->internal.listbase;
  Base *base = reinterpret_cast<Base *>(internal->link);

  if ((base->flag & BASE_SELECTED) != 0) {
    return false;
  }

  return true;
};

static PointerRNA rna_ViewLayer_depsgraph_get(PointerRNA *ptr)
{
  ID *id = ptr->owner_id;
  if (GS(id->name) == ID_SCE) {
    Scene *scene = id_cast<Scene *>(id);
    ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
    Depsgraph *depsgraph = BKE_scene_get_depsgraph(scene, view_layer);
    return RNA_pointer_create_with_parent(*ptr, RNA_Depsgraph, depsgraph);
  }
  return {};
}

static void rna_ViewLayer_remove_aov(ViewLayer *view_layer, ReportList *reports, ViewLayerAOV *aov)
{
  if (BLI_findindex(&view_layer->aovs, aov) == -1) {
    BKE_reportf(reports, RPT_ERROR, "AOV not found in view-layer '%s'", view_layer->name);
    return;
  }
  BKE_view_layer_remove_aov(view_layer, aov);
}

static void rna_LayerObjects_selected_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  rna_iterator_listbase_begin(
      iter, ptr, BKE_view_layer_object_bases_get(view_layer), rna_ViewLayer_objects_selected_skip);
}

static void rna_ViewLayer_update_tagged(ID *id_ptr,
                                        ViewLayer *view_layer,
                                        Main *bmain,
                                        ReportList *reports)
{
  Scene *scene = id_cast<Scene *>(id_ptr);
  Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(bmain, scene, view_layer);

  if (DEG_is_evaluating(depsgraph)) {
    BKE_report(reports, RPT_ERROR, "Dependency graph update requested during evaluation");
    return;
  }

#  ifdef WITH_PYTHON
  /* Allow drivers to be evaluated */
  BPy_BEGIN_ALLOW_THREADS;
#  endif

  /* NOTE: This is similar to CTX_data_depsgraph_pointer(). Ideally such access would be
   * de-duplicated across all possible cases, but for now this is safest and easiest way to go.
   *
   * The reason for this is that it's possible to have Python operator which asks view layer to
   * be updated. After re-do of such operator view layer's dependency graph will not be marked
   * as active. */
  DEG_make_active(depsgraph);
  BKE_scene_graph_update_tagged(depsgraph, bmain);

#  ifdef WITH_PYTHON
  BPy_END_ALLOW_THREADS;
#  endif
}

static void rna_ObjectBase_select_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Base *base = static_cast<Base *>(ptr->data);
  short mode = (base->flag & BASE_SELECTED) ? ed::object::BA_SELECT : ed::object::BA_DESELECT;
  ed::object::base_select(base, ed::object::eObjectSelect_Mode(mode));
}

static void rna_ObjectBase_hide_viewport_update(bContext *C, PointerRNA * /*ptr*/)
{
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  BKE_view_layer_need_resync_tag(view_layer);
  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);
  WM_event_add_notifier(C, NC_SCENE | ND_OB_SELECT, scene);
}

static void rna_LayerCollection_name_get(PointerRNA *ptr, char *value)
{
  ID *id = id_cast<ID *>((static_cast<LayerCollection *>(ptr->data))->collection);
  strcpy(value, id->name + 2);
}

int rna_LayerCollection_name_length(PointerRNA *ptr)
{
  ID *id = id_cast<ID *>((static_cast<LayerCollection *>(ptr->data))->collection);
  return strlen(id->name + 2);
}

static void rna_LayerCollection_flag_set(PointerRNA *ptr,
                                         const bool value,
                                         const eLayerCollection_Flag flag)
{
  LayerCollection *layer_collection = static_cast<LayerCollection *>(ptr->data);
  Collection *collection = layer_collection->collection;

  if (collection->flag & COLLECTION_IS_MASTER) {
    return;
  }

  if (value) {
    layer_collection->flag |= flag;
  }
  else {
    layer_collection->flag &= ~flag;
  }
}

static void rna_LayerCollection_exclude_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_EXCLUDE);
}

static void rna_LayerCollection_holdout_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_HOLDOUT);
}

static void rna_LayerCollection_indirect_only_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_INDIRECT_ONLY);
}

static void rna_LayerCollection_hide_viewport_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_HIDE);
}

static void rna_LayerCollection_exclude_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);

  /* Set/Unset it recursively to match the behavior of excluding via the menu or shortcuts. */
  const bool exclude = (lc->flag & LAYER_COLLECTION_EXCLUDE) != 0;
  BKE_layer_collection_set_flag(lc, LAYER_COLLECTION_EXCLUDE, exclude);

  BKE_view_layer_need_resync_tag(view_layer);

  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);
  if (!exclude) {
    /* We need to update animation of objects added back to the scene through enabling this view
     * layer. */
    FOREACH_OBJECT_BEGIN (bmain, scene, view_layer, ob) {
      DEG_id_tag_update(&ob->id, ID_RECALC_ANIMATION);
    }
    FOREACH_OBJECT_END;
  }

  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, nullptr);
  if (exclude) {
    ed::object::base_active_refresh(bmain, scene, view_layer);
  }
}

static void rna_LayerCollection_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);

  BKE_view_layer_need_resync_tag(view_layer);

  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);

  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, nullptr);
  WM_main_add_notifier(NC_IMAGE | ND_LAYER_CONTENT, nullptr);
}

static bool rna_LayerCollection_has_objects(LayerCollection *lc)
{
  return (lc->runtime_flag & LAYER_COLLECTION_HAS_OBJECTS) != 0;
}

static bool rna_LayerCollection_has_selected_objects(LayerCollection *lc,
                                                     Main *bmain,
                                                     ViewLayer *view_layer)
{
  for (Scene &scene : bmain->scenes) {
    for (ViewLayer &scene_view_layer : scene.view_layers) {
      if (&scene_view_layer == view_layer) {
        return BKE_layer_collection_has_selected_objects(*bmain, &scene, view_layer, lc);
      }
    }
  }
  return false;
}

void rna_LayerCollection_children_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  rna_iterator_listbase_begin(iter, ptr, &lc->layer_collections, nullptr);
}

static bool rna_LayerCollection_children_lookupint(PointerRNA *ptr, int key, PointerRNA *r_ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  /* TODO: replace by using RNA ancestors. */
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  LayerCollection *child = static_cast<LayerCollection *>(
      BLI_findlink(&lc->layer_collections, key));
  if (!child) {
    return false;
  }
  rna_pointer_create_with_ancestors(*ptr, RNA_LayerCollection, child, *r_ptr);
  return true;
}

static bool rna_LayerCollection_children_lookupstring(PointerRNA *ptr,
                                                      const char *key,
                                                      PointerRNA *r_ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  /* TODO: replace by using RNA ancestors. */
  ViewLayer *view_layer = BKE_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BKE_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  for (LayerCollection &child : lc->layer_collections) {
    if (STREQ(child.collection->id.name + 2, key)) {
      rna_pointer_create_with_ancestors(*ptr, RNA_LayerCollection, &child, *r_ptr);
      return true;
    }
  }
  return false;
}

}  // namespace blender

#else
#  include "rna_layer_define.hh"
#endif
