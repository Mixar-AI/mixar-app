/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */


static void stats_object_pose(const Object *ob, SceneStats *stats)
{
  if (ob->pose) {
    bArmature *arm = id_cast<bArmature *>(ob->data);

    for (bPoseChannel &pchan : ob->pose->chanbase) {
      stats->totbone++;
      if ((pchan.flag & POSE_SELECTED)) {
        if (BKE_pose_is_bonecoll_visible(arm, &pchan)) {
          stats->totbonesel++;
        }
      }
    }
  }
}

static bool stats_is_object_dynamic_topology_sculpt(const Object *ob)
{
  return (ob->mode == OB_MODE_SCULPT && ob->runtime->sculpt_session &&
          ob->runtime->sculpt_session->bm);
}

static void stats_object_mesh_paint(const Object *ob, SceneStats *stats)
{
  const SculptSession *ss = ob->runtime->sculpt_session;
  const bke::pbvh::Tree *pbvh = bke::object::pbvh_get(*ob);
  if (ss == nullptr || pbvh == nullptr) {
    return;
  }

  switch (pbvh->type()) {
    case bke::pbvh::Type::Mesh: {
      const Mesh &mesh = *id_cast<const Mesh *>(ob->data);
      stats->totvertactive = mesh.verts_num;
      stats->totfaceactive = mesh.faces_num;
      break;
    }
    case bke::pbvh::Type::BMesh:
      stats->totvertactive = ob->runtime->sculpt_session->bm->totvert;
      stats->tottriactive = ob->runtime->sculpt_session->bm->totface;
      break;
    case bke::pbvh::Type::Grids:
      stats->totvertactive = BKE_sculpt_get_grid_num_verts(*ob);
      stats->totfaceactive = BKE_sculpt_get_grid_num_faces(*ob);
      break;
  }
}

/* Statistics displayed in info header. Called regularly on scene changes. */
static void stats_update(const Main *bmain,
                         Depsgraph *depsgraph,
                         const Scene *scene,
                         ViewLayer *view_layer,
                         View3D *v3d_local,
                         SceneStats *stats)
{
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);
  const Object *ob = BKE_view_layer_active_object_get(view_layer);
  const Object *obedit = BKE_view_layer_edit_object_get(view_layer);

  memset(stats, 0x0, sizeof(*stats));

  if (obedit && (ob->type != OB_GREASE_PENCIL)) {
    /* Edit Mode. */
    FOREACH_OBJECT_BEGIN (bmain, scene, view_layer, ob_iter) {
      if (ob_iter->base_flag & BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT) {
        if (ob_iter->mode & OB_MODE_EDIT) {
          stats_object_edit(ob_iter, stats);
          stats->totobjsel++;
        }
        else {
          /* Skip hidden objects in local view that are not in edit-mode,
           * an exception for edit-mode, in most other modes these would be considered hidden. */
          if (v3d_local && !BKE_object_is_visible_in_viewport(v3d_local, ob_iter)) {
            continue;
          }
        }
        stats->totobj++;
      }
    }
    FOREACH_OBJECT_END;
  }
  else if (ob && (ob->mode & OB_MODE_POSE)) {
    /* Pose Mode. */
    FOREACH_OBJECT_BEGIN (bmain, scene, view_layer, ob_iter) {
      if (ob_iter->base_flag & BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT) {
        if (ob_iter->mode & OB_MODE_POSE) {
          stats_object_pose(ob_iter, stats);
          stats->totobjsel++;
        }
        else {
          /* See comment for edit-mode. */
          if (v3d_local && !BKE_object_is_visible_in_viewport(v3d_local, ob_iter)) {
            continue;
          }
        }
        stats->totobj++;
      }
    }
    FOREACH_OBJECT_END;
  }
  else if (ob && BKE_object_use_sculptsession(ob->mode)) {
    stats_object_mesh_paint(ob, stats);
  }
  else if (ob && ob->mode == OB_MODE_SCULPT_CURVES) {
    const Curves &curves_id = *id_cast<Curves *>(ob->data);
    const bke::CurvesGeometry &curves = curves_id.geometry.wrap();
    stats->totvertactive += curves.points_num();
  }
  else {
    /* Objects. */
    Set<const Mesh *> objects_gset;
    /* Size hint only. Never build the base array to count it or assume
     * instances map one-to-one to meshes. Bound waste on linked scenes. */
    if (!v3d_local && view_layer->runtime &&
        view_layer->runtime->object_bases_array_mutex.is_cached())
    {
      const int64_t count = view_layer->object_bases_array().size();
      if (count >= 256) {
        objects_gset.reserve(std::min<int64_t>(count, 65536));
      }
    }
    DEGObjectIterSettings deg_iter_settings{};
    deg_iter_settings.depsgraph = depsgraph;
    deg_iter_settings.flags = DEG_OBJECT_ITER_FOR_RENDER_ENGINE_FLAGS;
    DEG_OBJECT_ITER_BEGIN (&deg_iter_settings, ob_iter) {
      stats_object(ob_iter, v3d_local, stats, objects_gset);
    }
    DEG_OBJECT_ITER_END;
  }
}

void ED_info_stats_clear(wmWindowManager *wm, ViewLayer *view_layer)
{
  MEM_SAFE_DELETE(view_layer->stats);

  for (wmWindow &win : wm->windows) {
    ViewLayer *view_layer_test = WM_window_get_active_view_layer(&win);
    if (view_layer != view_layer_test) {
      continue;
    }
    const bScreen *screen = WM_window_get_active_screen(&win);
    for (ScrArea &area : screen->areabase) {
      if (area.spacetype == SPACE_VIEW3D) {
        View3D *v3d = area.spacedata.first_as<View3D>();
        if (v3d->localvd) {
          ED_view3d_local_stats_free(v3d);
        }
      }
    }
  }
}

void ED_view3d_local_stats_free(View3D *v3d)
{
  MEM_SAFE_DELETE(v3d->runtime.local_stats);
}

static bool format_stats(
    Main *bmain, Scene *scene, ViewLayer *view_layer, View3D *v3d_local, SceneStatsFmt *stats_fmt)
{
  /* Create stats if they don't already exist. */
  SceneStats **stats_p = (v3d_local) ? &v3d_local->runtime.local_stats : &view_layer->stats;
  if (*stats_p == nullptr) {
    /* Don't access dependency graph if interface is marked as locked. */
    wmWindowManager *wm = bmain->wm.first();
    if (wm->runtime->is_interface_locked) {
      return false;
    }
    Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(bmain, scene, view_layer);
    *stats_p = MEM_new_uninitialized<SceneStats>(__func__);
    Mixar_StallScope scope("ui", "stats_recount");
    stats_update(bmain, depsgraph, scene, view_layer, v3d_local, *stats_p);
  }

  SceneStats *stats = *stats_p;

  /* Generate formatted numbers. */
#define SCENE_STATS_FMT_INT(_id) BLI_str_format_uint64_grouped(stats_fmt->_id, stats->_id)

  SCENE_STATS_FMT_INT(totvert);
  SCENE_STATS_FMT_INT(totvertsel);
  SCENE_STATS_FMT_INT(totvertactive);

  SCENE_STATS_FMT_INT(totedge);
  SCENE_STATS_FMT_INT(totedgesel);

  SCENE_STATS_FMT_INT(totface);
  SCENE_STATS_FMT_INT(totfacesel);
  SCENE_STATS_FMT_INT(totfaceactive);

  SCENE_STATS_FMT_INT(totbone);
  SCENE_STATS_FMT_INT(totbonesel);

  SCENE_STATS_FMT_INT(totobj);
  SCENE_STATS_FMT_INT(totobjsel);

  SCENE_STATS_FMT_INT(totlamp);
  SCENE_STATS_FMT_INT(totlampsel);

  SCENE_STATS_FMT_INT(tottri);
  SCENE_STATS_FMT_INT(tottrisel);
  SCENE_STATS_FMT_INT(tottriactive);

  SCENE_STATS_FMT_INT(totgplayer);
  SCENE_STATS_FMT_INT(totgpframe);
  SCENE_STATS_FMT_INT(totgpstroke);

  SCENE_STATS_FMT_INT(totpoints);
  SCENE_STATS_FMT_INT(totpointsel);
  SCENE_STATS_FMT_INT(totcurves);
  SCENE_STATS_FMT_INT(totcurvesel);

#undef SCENE_STATS_FMT_INT
  return true;
}

static void get_stats_string(char *info,
                             int len,
                             size_t *ofs,
                             const Main &bmain,
                             const Scene *scene,
                             ViewLayer *view_layer,
                             SceneStatsFmt *stats_fmt)
{
  BKE_view_layer_synced_ensure(bmain, scene, view_layer);
  Object *ob = BKE_view_layer_active_object_get(view_layer);
  eObjectMode object_mode = ob ? ob->mode : OB_MODE_OBJECT;
  LayerCollection *layer_collection = BKE_view_layer_active_collection_get(view_layer);

  if (object_mode == OB_MODE_OBJECT) {
    *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                   len - *ofs,
                                   "%s | ",
                                   BKE_collection_ui_name_get(layer_collection->collection));
  }

  if (ob) {
    *ofs += BLI_snprintf_utf8_rlen(info + *ofs, len - *ofs, "%s | ", ob->id.name + 2);
  }

  if ((ob) && (ob->type == OB_GREASE_PENCIL)) {
    *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                   len - *ofs,

                                   IFACE_("Layers:%s | Frames:%s | Strokes:%s | Points:%s"),
                                   stats_fmt->totgplayer,
                                   stats_fmt->totgpframe,
                                   stats_fmt->totgpstroke,
                                   stats_fmt->totpoints);
    return;
  }

  if (ob && ob->mode == OB_MODE_EDIT) {
    if (BKE_keyblock_from_object(ob)) {
      *ofs += BLI_strncpy_utf8_rlen(info + *ofs, IFACE_("(Key) "), len - *ofs);
    }

    if (ob->type == OB_MESH) {
      *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                     len - *ofs,

                                     IFACE_("Verts:%s/%s | Edges:%s/%s | Faces:%s/%s | Tris:%s"),
                                     stats_fmt->totvertsel,
                                     stats_fmt->totvert,
                                     stats_fmt->totedgesel,
                                     stats_fmt->totedge,
                                     stats_fmt->totfacesel,
                                     stats_fmt->totface,
                                     stats_fmt->tottri);
    }
    else if (ob->type == OB_ARMATURE) {
      *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                     len - *ofs,

                                     IFACE_("Joints:%s/%s | Bones:%s/%s"),
                                     stats_fmt->totvertsel,
                                     stats_fmt->totvert,
                                     stats_fmt->totbonesel,
                                     stats_fmt->totbone);
    }
    else if (ob->type == OB_CURVES) {
      *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                     len - *ofs,
                                     IFACE_("Points:%s/%s"),
                                     stats_fmt->totvertsel,
                                     stats_fmt->totpoints);
    }
    else if (ob->type == OB_POINTCLOUD) {
      *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                     len - *ofs,
                                     IFACE_("Points:%s/%s"),
                                     stats_fmt->totvertsel,
                                     stats_fmt->totpoints);
    }
    else {
      *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                     len - *ofs,
                                     IFACE_("Verts:%s/%s"),
                                     stats_fmt->totvertsel,
                                     stats_fmt->totvert);
    }
  }
  else if (ob && (object_mode & OB_MODE_POSE)) {
    *ofs += BLI_snprintf_utf8_rlen(
        info + *ofs, len - *ofs, IFACE_("Bones:%s/%s"), stats_fmt->totbonesel, stats_fmt->totbone);
  }
  else if (ob && (ob->type == OB_CURVES)) {
    const char *count = (object_mode == OB_MODE_SCULPT_CURVES) ? stats_fmt->totvertactive :
                                                                 stats_fmt->totpoints;
    *ofs += BLI_snprintf_utf8_rlen(info + *ofs, len - *ofs, IFACE_("Points:%s"), count);
  }
  else if (ob && BKE_object_use_sculptsession(ob->mode)) {
    if (stats_is_object_dynamic_topology_sculpt(ob)) {
      *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                     len - *ofs,

                                     IFACE_("Verts:%s | Tris:%s"),
                                     stats_fmt->totvertactive,
                                     stats_fmt->tottriactive);
    }
    else {
      *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                     len - *ofs,

                                     IFACE_("Verts:%s | Faces:%s"),
                                     stats_fmt->totvertactive,
                                     stats_fmt->totfaceactive);
    }
  }
  else {
    *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                   len - *ofs,

                                   IFACE_("Verts:%s | Faces:%s | Tris:%s"),
                                   stats_fmt->totvert,
                                   stats_fmt->totface,
                                   stats_fmt->tottri);
  }

  if (!STREQ(&stats_fmt->totobj[0], "0")) {
    *ofs += BLI_snprintf_utf8_rlen(info + *ofs,
                                   len - *ofs,

                                   IFACE_(" | Objects:%s/%s"),
                                   stats_fmt->totobjsel,
                                   stats_fmt->totobj);
  }
}
