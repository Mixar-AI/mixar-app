/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */


namespace ed::outliner {

static void outliner_select_sync_from_object(ViewLayer *view_layer,
                                             Object *obact,
                                             TreeElement *te,
                                             TreeStoreElem *tselem)
{
  Object *ob = id_cast<Object *>(tselem->id);
  Base *base = (te->directdata) ? static_cast<Base *>(te->directdata) :
                                  BKE_view_layer_base_find(view_layer, ob);
  auto flags = tselem->flag & ~(TSE_ACTIVE | TSE_SELECTED);
  if (base && ob == obact) {
    flags |= TSE_ACTIVE;
  }
  if (base && (base->flag & BASE_SELECTED)) {
    flags |= TSE_SELECTED;
  }
  if (flags != tselem->flag) {
    tselem->flag = flags;
  }
}

static void outliner_select_sync_from_edit_bone(EditBone *ebone_active,
                                                TreeElement *te,
                                                TreeStoreElem *tselem)
{
  EditBone *ebone = static_cast<EditBone *>(te->directdata);

  if (ebone == ebone_active) {
    tselem->flag |= TSE_ACTIVE;
  }
  else {
    tselem->flag &= ~TSE_ACTIVE;
  }

  if (ebone->flag & BONE_SELECTED) {
    tselem->flag |= TSE_SELECTED;
  }
  else {
    tselem->flag &= ~TSE_SELECTED;
  }
}

static void outliner_select_sync_from_pose_bone(bPoseChannel *pchan_active,
                                                TreeElement *te,
                                                TreeStoreElem *tselem)
{
  bPoseChannel *pchan = static_cast<bPoseChannel *>(te->directdata);

  if (pchan == pchan_active) {
    tselem->flag |= TSE_ACTIVE;
  }
  else {
    tselem->flag &= ~TSE_ACTIVE;
  }

  if (pchan->flag & POSE_SELECTED) {
    tselem->flag |= TSE_SELECTED;
  }
  else {
    tselem->flag &= ~TSE_SELECTED;
  }
}

static void outliner_select_sync_from_strip(Strip *strip_active, const TreeElement *te)
{
  TreeStoreElem *tselem = TREESTORE(te);

  const TreeElementStrip *te_strip = tree_element_cast<TreeElementStrip>(te);
  const Strip *strip = &te_strip->get_strip();

  if (strip == strip_active) {
    tselem->flag |= TSE_ACTIVE;
  }
  else {
    tselem->flag &= ~TSE_ACTIVE;
  }

  if (strip->flag & SEQ_SELECT) {
    tselem->flag |= TSE_SELECTED;
  }
  else {
    tselem->flag &= ~TSE_SELECTED;
  }
}

/**
 * Contains active object, bones, and strip for syncing to prevent getting active data
 * repeatedly throughout syncing to the outliner.
 */
struct SyncSelectActiveData {
  Object *object;
  EditBone *edit_bone;
  bPoseChannel *pose_channel;
  Strip *strip;
};

/** Sync select and active flags from active view layer, bones, and sequences to the outliner. */
static void outliner_sync_selection_to_outliner(ViewLayer *view_layer,
                                                LayerCollection *layer_collection,
                                                ListBaseT<TreeElement> *tree,
                                                SyncSelectActiveData *active_data,
                                                const SyncSelectTypes *sync_types,
                                                bool *r_any_new_active,
                                                short &idcode)
{
  for (TreeElement &te : *tree) {
    TreeStoreElem *tselem = TREESTORE(&te);
    const bool is_active_old = (tselem->flag & TSE_ACTIVE) && (tselem->flag & TSE_SELECTED);

    if ((tselem->type == TSE_SOME_ID) && te.idcode == ID_OB) {
      if (sync_types->object) {
        outliner_select_sync_from_object(view_layer, active_data->object, &te, tselem);
      }
    }
    else if (tselem->type == TSE_EBONE) {
      if (sync_types->edit_bone) {
        outliner_select_sync_from_edit_bone(active_data->edit_bone, &te, tselem);
      }
    }
    else if (tselem->type == TSE_POSE_CHANNEL) {
      if (sync_types->pose_bone) {
        outliner_select_sync_from_pose_bone(active_data->pose_channel, &te, tselem);
      }
    }
    else if (tselem->type == TSE_STRIP) {
      if (sync_types->seq_strip) {
        outliner_select_sync_from_strip(active_data->strip, &te);
      }
    }
    else if (outliner_is_collection_tree_element(&te)) {
      if (sync_types->collection) {
        Collection *collection = outliner_collection_from_tree_element(&te);
        if (layer_collection && (layer_collection->collection == collection)) {
          tselem->flag |= TSE_ACTIVE | TSE_SELECTED;
          *r_any_new_active = true;
        }
        else {
          tselem->flag &= ~(TSE_ACTIVE | TSE_SELECTED);
        }
      }
      else {
        /* Deselect collections when syncing non collection data-block, see: !164069 */
        tselem->flag &= ~(TSE_ACTIVE | TSE_SELECTED);
      }
    }
    else {
      tselem->flag &= ~(TSE_SELECTED | TSE_ACTIVE);
    }
    const bool is_active_new = (tselem->flag & TSE_ACTIVE) && (tselem->flag & TSE_SELECTED);
    if (is_active_new && !is_active_old) {
      *r_any_new_active = true;
      idcode = te.idcode;
    }
    /* Closed branches still need their selection state for operators. */
    if (!te.subtree.is_empty()) {
      outliner_sync_selection_to_outliner(view_layer,
                                          layer_collection,
                                          &te.subtree,
                                          active_data,
                                          sync_types,
                                          r_any_new_active,
                                          idcode);
    }
  }
}

/* Get active data from context */
static void get_sync_select_active_data(const bContext *C, SyncSelectActiveData *active_data)
{
  const Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  Scene *sequencer_scene = CTX_data_sequencer_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);
  active_data->object = BKE_view_layer_active_object_get(view_layer);
  active_data->edit_bone = CTX_data_active_bone(C);
  active_data->pose_channel = CTX_data_active_pose_bone(C);
  active_data->strip = sequencer_scene ? seq::select_active_get(sequencer_scene) : nullptr;
}

#include "mixar_outliner_sync.inc"

bool outliner_sync_selection(const bContext *C,
                             const TreeViewContext &tvc,
                             SpaceOutliner *space_outliner,
                             short &idcode)
{
  /* Set which types of data to sync from sync dirty flag and outliner display mode */
  SyncSelectTypes sync_types;
  const bool sync_required = outliner_sync_select_to_outliner_set_types(
      tvc, space_outliner, &sync_types);
  bool r_any_new_active = false;

  if (sync_required) {
    /* Store active object, bones, and strip */
    SyncSelectActiveData active_data;
    get_sync_select_active_data(C, &active_data);

    /* No callbacks or changes to the layer during this traversal. */
    const bool bases_ready = sync_types.object &&
                             BKE_view_layer_synced_ensure(*tvc.bmain, tvc.scene, tvc.view_layer);
    auto &index = space_outliner->runtime->index;
    const bool objects_only = bases_ready && !sync_types.collection &&
                              !sync_types.edit_bone && !sync_types.pose_bone &&
                              !sync_types.seq_strip && !tvc.ob_edit && !tvc.ob_pose &&
                              space_outliner->outlinevis == SO_VIEW_LAYER &&
                              (space_outliner->filter & SO_FILTER_NO_VIEW_LAYERS) &&
                              !space_outliner->search_string[0] &&
                              !outliner_requires_rebuild_on_select_or_active_change(space_outliner);
    if (objects_only && index && index->simple && index->synced &&
        index->generation == outliner_generation && !index->changes.is_empty() &&
        index->layer == tvc.view_layer && index->scene == tvc.scene->id.session_uid &&
        mixar_check_bases(*index, *tvc.view_layer))
    {
      static const bool verify = [] {
        const char *value = std::getenv("MIXAR_OUTLINER_VERIFY");
        return value && value[0] == '1' && !value[1];
      }();
      if (verify) {
        r_any_new_active = mixar_verify_delta(tvc, *space_outliner, active_data, sync_types, idcode);
      }
      else if (mixar_sync_objects(*index, tvc.view_layer, active_data.object)) {
        r_any_new_active = true;
        idcode = ID_OB;
      }
      index->sliced &= index->simple;
    }
    else {
      if (index) {
        index->sliced = false;
      }
      outliner_sync_selection_to_outliner(tvc.view_layer,
                                          tvc.layer_collection,
                                          &space_outliner->runtime->tree,
                                          &active_data,
                                          &sync_types,
                                          &r_any_new_active,
                                          idcode);
      if (index && index->simple && objects_only) {
        mixar_snapshot_bases(*index, *tvc.view_layer);
      }
    }
    if (index) {
      index->changes.clear();
      index->generation = outliner_generation;
      index->active = active_data.object ? active_data.object->id.session_uid : 0;
      index->scene = tvc.scene->id.session_uid;
      index->layer = tvc.view_layer;
      index->synced = objects_only && index->simple;
    }

    /* Keep any un-synced data in the dirty flag. */
    if (sync_types.object) {
      space_outliner->sync_select_dirty &= ~WM_OUTLINER_SYNC_SELECT_FROM_OBJECT;
    }
    if (sync_types.edit_bone) {
      space_outliner->sync_select_dirty &= ~WM_OUTLINER_SYNC_SELECT_FROM_EDIT_BONE;
    }
    if (sync_types.pose_bone) {
      space_outliner->sync_select_dirty &= ~WM_OUTLINER_SYNC_SELECT_FROM_POSE_BONE;
    }
    if (sync_types.seq_strip) {
      space_outliner->sync_select_dirty &= ~WM_OUTLINER_SYNC_SELECT_FROM_SEQUENCE;
    }
    if (sync_types.collection) {
      space_outliner->sync_select_dirty &= ~WM_OUTLINER_SYNC_SELECT_FROM_COLLECTION;
    }
  }

  return r_any_new_active;
}

}  // namespace ed::outliner
}  // namespace blender
