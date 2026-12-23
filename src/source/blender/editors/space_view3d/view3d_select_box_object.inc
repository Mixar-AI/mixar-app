/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

static void object_select_tag_updates(bContext &C, Scene &scene)
{
  DEG_id_tag_update(&scene.id, ID_RECALC_SELECT);
  WM_event_add_notifier(&C, NC_SCENE | ND_OB_SELECT, &scene);
}

static bool do_object_box_select(bContext *C,
                                 const ViewContext *vc,
                                 const rcti *rect,
                                 const eSelectOp sel_op)
{
  View3D *v3d = vc->v3d;

  GPUSelectBuffer buffer;
  const eV3DSelectObjectFilter select_filter = ED_view3d_select_filter_from_mode(
      vc->scene, v3d, vc->obact);
  const int hits = view3d_gpu_select(
      vc, &buffer, rect, VIEW3D_SELECT_ALL, select_filter, eV3DSelectShape::BOX);
  BKE_view_layer_synced_ensure(*vc->bmain, vc->scene, vc->view_layer);
  for (Base &base : *BKE_view_layer_object_bases_get(vc->view_layer)) {
    base.object->id.tag &= ~ID_TAG_DOIT;
  }

  bool changed = false;
  if (SEL_OP_USE_PRE_DESELECT(sel_op)) {
    changed |= object_deselect_all_visible(*vc->bmain, vc->scene, vc->view_layer, vc->v3d);
  }

  ListBaseT<Base> *object_bases = BKE_view_layer_object_bases_get(vc->view_layer);
  if ((hits == -1) && !SEL_OP_USE_OUTSIDE(sel_op)) {
    if (changed) {
      object_select_tag_updates(*C, *vc->scene);
      return true;
    }
  }

  Map<uint32_t, Base *> base_by_object_select_id;
  for (Base &base : *object_bases) {
    if (BASE_SELECTABLE(v3d, &base)) {
      const uint32_t select_id = base.object->runtime->select_id;
      if ((select_id & 0x0000FFFF) != 0) {
        const uint hit_object = select_id & 0xFFFF;
        base_by_object_select_id.add(hit_object, &base);
      }
    }
  }

  /* The draw order doesn't always match the order we populate the engine, see: #51695. */
  qsort(buffer.storage.data(), hits, sizeof(GPUSelectResult), gpu_bone_select_buffer_cmp);

  Set<Base *> bases_inside;
  for (const GPUSelectResult *buf_iter = buffer.storage.data(), *buf_end = buf_iter + hits;
       buf_iter < buf_end;
       buf_iter++)
  {
    const uint32_t select_id = buf_iter->id;
    const uint32_t hit_object = select_id & 0xFFFF;
    if (Base *base = base_by_object_select_id.lookup_default(hit_object, nullptr)) {
      bases_inside.add(base);
    }
  }

  for (Base *base = object_bases->first(); base && hits; base = base->next) {
    if (BASE_SELECTABLE(v3d, base)) {
      const bool is_select = base->flag & BASE_SELECTED;
      const bool is_inside = bases_inside.contains(base);
      const int sel_op_result = ED_select_op_action_deselected(sel_op, is_select, is_inside);
      if (sel_op_result != -1) {
        ed::object::base_select(base,
                                sel_op_result ? ed::object::BA_SELECT : ed::object::BA_DESELECT);
        changed = true;
      }
    }
  }

  if (changed) {
    object_select_tag_updates(*C, *vc->scene);
  }
  return changed;
}

/*
 * NOTE(@theeth): Regarding the logic use here.
 * The buffer and #ListBaseT have the same relative order, which makes the selection
 * very simple. Loop through both data sets at the same time, if the color
 * is the same as the object, we have a hit and can move to the next color
 * and object pair, if not, just move to the next object,
 * keeping the same color until we have a hit. */
static void process_pose_bone_hits(GPUSelectBuffer &buffer,
                                   const int hits,
                                   const Span<Base *> bases)
{
  if (hits <= 0) {
    /* No need to loop if there's no hit. */
    return;
  }

  /* The draw order doesn't always match the order we populate the engine, see: #51695. */
  qsort(buffer.storage.data(), hits, sizeof(GPUSelectResult), gpu_bone_select_buffer_cmp);

  for (const GPUSelectResult *buf_iter = buffer.storage.data(), *buf_end = buf_iter + hits;
       buf_iter < buf_end;
       buf_iter++)
  {
    if (!ED_armature_selectresult_is_bone(*buf_iter)) {
      continue;
    }

    bPoseChannel *pose_bone;
    Base *base = ED_armature_base_and_pchan_from_select_buffer(bases, buf_iter->id, &pose_bone);

    if (base == nullptr) {
      continue;
    }

    /* Loop over contiguous bone hits for 'base'. */
    for (; buf_iter != buf_end; buf_iter++) {
      /* should never fail */
      if (pose_bone != nullptr) {
        base->object->id.tag |= ID_TAG_DOIT;
        pose_bone->runtime.flag |= POSE_RUNTIME_IN_SELECTION_AREA;
      }

      /* Select the next bone if we're not switching bases. */
      if (buf_iter + 1 != buf_end) {
        const GPUSelectResult *col_next = buf_iter + 1;
        if ((base->object->runtime->select_id & 0x0000FFFF) != (col_next->id & 0x0000FFFF)) {
          break;
        }
        if (base->object->pose != nullptr) {
          const uint hit_bone = (col_next->id & ~BONESEL_ANY) >> 16;
          bPoseChannel *next = static_cast<bPoseChannel *>(
              BLI_findlink(&base->object->pose->chanbase, hit_bone));
          pose_bone = next;
        }
        else {
          pose_bone = nullptr;
        }
      }
    }
  }
}

static bool do_pose_box_select(bContext *C,
                               const ViewContext *vc,
                               const rcti *rect,
                               const eSelectOp sel_op)
{
  Vector<Base *> bases = do_pose_tag_select_op_prepare(vc);

  /* Selection buffer has bones potentially too. */
  GPUSelectBuffer buffer;
  const eV3DSelectObjectFilter select_filter = ED_view3d_select_filter_from_mode(
      vc->scene, vc->v3d, vc->obact);
  const int hits = view3d_gpu_select(
      vc, &buffer, rect, VIEW3D_SELECT_ALL, select_filter, eV3DSelectShape::BOX);
  process_pose_bone_hits(buffer, hits, bases);

  const bool changed_multi = do_pose_tag_select_op_exec(bases, sel_op);
  if (changed_multi) {
    DEG_id_tag_update(&vc->scene->id, ID_RECALC_SELECT);
    WM_event_add_notifier(C, NC_SCENE | ND_OB_SELECT, vc->scene);
  }

  return changed_multi;
}

static bool do_grease_pencil_box_select(const ViewContext *vc,
                                        const rcti *rect,
                                        const eSelectOp sel_op)
{
  Object *object = (vc->obedit ? vc->obedit : vc->obact);
  const Object *ob_eval = DEG_get_evaluated(vc->depsgraph, object);
  const GreasePencil &grease_pencil = *id_cast<GreasePencil *>(object->data);
  const bke::AttrDomain selection_domain = ED_grease_pencil_selection_domain_get(
      vc->scene->toolsettings, object);

  return ed::greasepencil::selection_update(
      vc,
      sel_op,
      [&](const ed::greasepencil::MutableDrawingInfo &info,
          const IndexMask &mask,
          const StringRef attribute_name,
          IndexMaskMemory &memory) {
        bke::CurvesGeometry &curves = info.drawing.strokes_for_write();
        const bke::greasepencil::Layer &layer = grease_pencil.layer(info.layer_index);
        const bke::crazyspace::GeometryDeformation deformation =
            bke::crazyspace::get_evaluated_grease_pencil_drawing_deformation(
                ob_eval, *object, info.drawing);
        const IndexMask visible_handle_elements =
            ed::greasepencil::retrieve_visible_bezier_handle_elements(
                *object,
                info.drawing,
                info.layer_index,
                selection_domain,
                vc->v3d->overlay.handle_display,
                memory);
        const float4x4 layer_to_world = layer.to_world_space(*ob_eval);
        const float4x4 projection = ED_view3d_ob_project_mat_get_from_obmat(vc->rv3d,
                                                                            layer_to_world);

        return ed::curves::select_box_mask(*vc,
                                           curves,
                                           deformation,
                                           projection,
                                           mask,
                                           visible_handle_elements,
                                           selection_domain,
                                           attribute_name,
                                           *rect,
                                           memory);
      });
}

static bool do_curves_select_box(const ViewContext &vc,
                                 const Object *object,
                                 const rcti *rect,
                                 const eSelectOp sel_op)
{
  Curves &curves_id = *id_cast<Curves *>(object->data);
  bke::CurvesGeometry &curves = curves_id.geometry.wrap();
  bke::crazyspace::GeometryDeformation deformation =
      bke::crazyspace::get_evaluated_curves_deformation(*vc.depsgraph, *object);
  const bke::AttrDomain selection_domain = bke::AttrDomain(curves_id.selection_domain);
  const float4x4 projection = ED_view3d_ob_project_mat_get(vc.rv3d, object);
  const IndexRange elements(curves.attributes().domain_size(selection_domain));

  return ed::curves::select_box(
      vc, curves, deformation, projection, elements, elements, selection_domain, *rect, sel_op);
}

static bool do_curves_sculpt_box_select(const ViewContext &vc,
                                        const rcti *rect,
                                        const eSelectOp sel_op)
{
  const Object *object = (vc.obedit ? vc.obedit : vc.obact);
  return do_curves_select_box(vc, object, rect, sel_op);
}

static wmOperatorStatus view3d_box_select_exec(bContext *C, wmOperator *op)
{
  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
  rcti rect;
  bool changed_multi = false;

  wmGenericUserData wm_userdata_buf = {nullptr, nullptr, false};
  wmGenericUserData *wm_userdata = &wm_userdata_buf;

  view3d_operator_needs_gpu(C);
  BKE_object_update_select_id(CTX_data_main(C));

  /* setup view context for argument to callbacks */
  ViewContext vc = ED_view3d_viewcontext_init(C, depsgraph);

  eSelectOp sel_op = static_cast<eSelectOp>(RNA_enum_get(op->ptr, "mode"));
  WM_operator_properties_border_to_rcti(op, &rect);

  if (vc.obedit) {
    FOREACH_OBJECT_IN_MODE_BEGIN (
        vc.bmain, vc.scene, vc.view_layer, vc.v3d, vc.obedit->type, vc.obedit->mode, ob_iter)
    {
      ED_view3d_viewcontext_init_object(&vc, ob_iter);
      bool changed = false;

      switch (vc.obedit->type) {
        case OB_MESH:
          vc.em = BKE_editmesh_from_object(vc.obedit);
          changed = do_mesh_box_select(&vc, wm_userdata, &rect, sel_op);
          if (changed) {
            DEG_id_tag_update(vc.obedit->data, ID_RECALC_SELECT);
            WM_event_add_notifier(C, NC_GEOM | ND_SELECT, vc.obedit->data);
          }
          break;
        case OB_CURVES_LEGACY:
        case OB_SURF:
          changed = do_nurbs_box_select(&vc, &rect, sel_op);
          if (changed) {
            DEG_id_tag_update(vc.obedit->data, ID_RECALC_SELECT);
            WM_event_add_notifier(C, NC_GEOM | ND_SELECT, vc.obedit->data);
          }
          break;
        case OB_MBALL:
          changed = do_meta_box_select(&vc, &rect, sel_op);
          if (changed) {
            DEG_id_tag_update(vc.obedit->data, ID_RECALC_SELECT);
            WM_event_add_notifier(C, NC_GEOM | ND_SELECT, vc.obedit->data);
          }
          break;
        case OB_ARMATURE:
          changed = do_armature_box_select(&vc, &rect, sel_op);
          if (changed) {
            DEG_id_tag_update(&vc.obedit->id, ID_RECALC_SELECT);
            WM_event_add_notifier(C, NC_OBJECT | ND_BONE_SELECT, vc.obedit);
            ED_outliner_select_sync_from_edit_bone_tag(C);
          }
          break;
        case OB_LATTICE:
          changed = do_lattice_box_select(&vc, &rect, sel_op);
          if (changed) {
            DEG_id_tag_update(vc.obedit->data, ID_RECALC_SELECT);
            WM_event_add_notifier(C, NC_GEOM | ND_SELECT, vc.obedit->data);
          }
          break;
        case OB_CURVES: {
          changed = do_curves_select_box(vc, vc.obedit, &rect, sel_op);
          if (changed) {
            DEG_id_tag_update(vc.obedit->data, ID_RECALC_GEOMETRY);
            WM_event_add_notifier(C, NC_GEOM | ND_DATA, vc.obedit->data);
          }
          break;
        }
        case OB_POINTCLOUD: {
          PointCloud &pointcloud = *id_cast<PointCloud *>(vc.obedit->data);
          const float4x4 projection = ED_view3d_ob_project_mat_get(vc.rv3d, vc.obedit);
          changed = ed::pointcloud::select_box(pointcloud, *vc.region, projection, rect, sel_op);
          if (changed) {
            /* Use #ID_RECALC_GEOMETRY instead of #ID_RECALC_SELECT because it is handled as a
             * generic attribute for now. */
            DEG_id_tag_update(vc.obedit->data, ID_RECALC_GEOMETRY);
            WM_event_add_notifier(C, NC_GEOM | ND_DATA, vc.obedit->data);
          }
          break;
        }
        case OB_GREASE_PENCIL: {
          changed = do_grease_pencil_box_select(&vc, &rect, sel_op);
          break;
        }
        default:
          BLI_assert_msg(0, "box select on incorrect object type");
          break;
      }
      changed_multi |= changed;
    }
    FOREACH_OBJECT_IN_MODE_END;
  }
  else { /* No edit-mode, unified for bones and objects. */
    if (vc.obact && BKE_paint_select_face_test(vc.obact)) {
      changed_multi = do_paintface_box_select(&vc, wm_userdata, &rect, sel_op);
    }
    else if (vc.obact && BKE_paint_select_vert_test(vc.obact)) {
      changed_multi = do_paintvert_box_select(&vc, wm_userdata, &rect, sel_op);
    }
    else if (vc.obact && BKE_paint_select_grease_pencil_test(vc.obact)) {
      changed_multi = do_grease_pencil_box_select(&vc, &rect, sel_op);
    }
    else if (vc.obact && (vc.obact->mode & OB_MODE_SCULPT_CURVES) && (vc.obact->type == OB_CURVES))
    {
      changed_multi = do_curves_sculpt_box_select(vc, &rect, sel_op);
      if (changed_multi) {
        DEG_id_tag_update(vc.obact->data, ID_RECALC_GEOMETRY);
        WM_event_add_notifier(C, NC_GEOM | ND_DATA, vc.obact->data);
      }
    }
    else if (vc.obact && vc.obact->mode & OB_MODE_PARTICLE_EDIT) {
      changed_multi = PE_box_select(C, &rect, sel_op);
    }
    else if (vc.obact && ((vc.obact->mode & OB_MODE_POSE) ||
                          ((vc.obact->mode & OB_MODE_WEIGHT_PAINT) &&
                           BKE_object_pose_armature_get_with_wpaint_check(vc.obact))))
    {
      changed_multi = do_pose_box_select(C, &vc, &rect, sel_op);
      if (changed_multi) {
        ED_outliner_select_sync_from_pose_bone_tag(C);
      }
    }
    else { /* object mode with none active */
      changed_multi = do_object_box_select(C, &vc, &rect, sel_op);
      if (changed_multi) {
        ED_outliner_select_sync_from_object_tag(C);
      }
    }
  }

  WM_generic_user_data_free(wm_userdata);

  if (changed_multi) {
    return OPERATOR_FINISHED;
  }
  return OPERATOR_CANCELLED;
}

void VIEW3D_OT_select_box(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Box Select";
  ot->description = "Select items using box selection";
  ot->idname = "VIEW3D_OT_select_box";

  /* API callbacks. */
  ot->invoke = WM_gesture_box_invoke;
  ot->exec = view3d_box_select_exec;
  ot->modal = WM_gesture_box_modal;
  ot->poll = view3d_selectable_data;
  ot->cancel = WM_gesture_box_cancel;

  /* flags */
  ot->flag = OPTYPE_UNDO;

  /* rna */
  WM_operator_properties_gesture_box(ot);
  WM_operator_properties_select_operation(ot);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Circle Select
 * \{ */

struct CircleSelectUserData {
  const ViewContext *vc;
  bool select;
  int mval[2];
  float mval_fl[2];
  float radius;
  float radius_squared;
  eBezTriple_Flag select_flag;

  /** Only for edit-mesh selection. */
  BMesh *bm = nullptr;
  UVSyncSelectFromMesh *uv_selctx = nullptr;

  /* runtime */
  bool is_changed;
};

static void view3d_userdata_circleselect_init(CircleSelectUserData *r_data,
                                              const ViewContext *vc,
                                              const bool select,
                                              const int mval[2],
                                              const float rad)
{
  r_data->vc = vc;
  r_data->select = select;
  copy_v2_v2_int(r_data->mval, mval);
  r_data->mval_fl[0] = mval[0];
  r_data->mval_fl[1] = mval[1];

  r_data->radius = rad;
  r_data->radius_squared = rad * rad;

  /* SELECT by default, but can be changed if needed (only few cases use and respect this). */
  r_data->select_flag = BEZT_FLAG_SELECT;

  /* runtime */
  r_data->is_changed = false;
}
