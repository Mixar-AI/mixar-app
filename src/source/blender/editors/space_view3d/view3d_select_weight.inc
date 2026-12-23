/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/**
 * Mouse selection in weight paint.
 * Called via generic mouse select operator.
 *
 * \return True when pick finds an element or the selection changed.
 */
static bool ed_wpaint_vertex_select_pick(bContext *C,
                                         const int mval[2],
                                         const SelectPick_Params &params,
                                         Object *obact)
{
  View3D *v3d = CTX_wm_view3d(C);
  const bool use_zbuf = !XRAY_ENABLED(v3d);

  Mesh *mesh = id_cast<Mesh *>(obact->data); /* already checked for nullptr */
  uint index = 0;
  bool changed = false;

  bool found = ED_mesh_pick_vert(C, obact, mval, ED_MESH_PICK_DEFAULT_VERT_DIST, use_zbuf, &index);

  bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
  bke::AttributeWriter<bool> select_vert = attributes.lookup_or_add_for_write<bool>(
      ".select_vert", bke::AttrDomain::Point);

  if (params.sel_op == SEL_OP_SET) {
    if ((found && params.select_passthrough) && select_vert.varray[index]) {
      found = false;
    }
    else if (found || params.deselect_all) {
      /* Deselect everything. */
      changed |= paintface_deselect_all_visible(C, obact, SEL_DESELECT, false);
    }
  }

  if (found) {
    switch (params.sel_op) {
      case SEL_OP_ADD: {
        select_vert.varray.set(index, true);
        break;
      }
      case SEL_OP_SUB: {
        select_vert.varray.set(index, false);
        break;
      }
      case SEL_OP_XOR: {
        select_vert.varray.set(index, !select_vert.varray[index]);
        break;
      }
      case SEL_OP_SET: {
        paintvert_deselect_all_visible(obact, SEL_DESELECT, false);
        select_vert.varray.set(index, true);
        break;
      }
      case SEL_OP_AND: {
        BLI_assert_unreachable(); /* Doesn't make sense for picking. */
        break;
      }
    }

    /* update mselect */
    if (select_vert.varray[index]) {
      BKE_mesh_mselect_active_set(mesh, index, ME_VSEL);
    }
    else {
      BKE_mesh_mselect_validate(mesh);
    }

    select_vert.finish();

    paintvert_flush_flags(obact);

    changed = true;
  }
  else {
    select_vert.finish();
  }

  if (changed) {
    paintvert_tag_select_update(C, obact);
  }

  return changed || found;
}

struct ClosestPointCloud {
  PointCloud *pointcloud = nullptr;
  ed::pointcloud::FindClosestData elem;
};

/**
 * Cursor selection for all point cloud objects in edit mode.
 *
 * \returns true if the selection changed.
 */
static bool pointcloud_select_pick(bContext &C, const int2 mval, const SelectPick_Params &params)
{
  using namespace blender::ed;
  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(&C);
  /* Setup view context for argument to callbacks. */
  const ViewContext vc = ED_view3d_viewcontext_init(&C, depsgraph);

  const Vector<Base *> bases = BKE_view_layer_array_from_bases_in_edit_mode_unique_data(
      *vc.bmain, vc.scene, vc.view_layer, vc.v3d);

  const ClosestPointCloud closest = threading::parallel_reduce(
      bases.index_range(),
      1L,
      ClosestPointCloud(),
      [&](const IndexRange range, const ClosestPointCloud &init) {
        ClosestPointCloud new_closest = init;
        for (Base *base : bases.as_span().slice(range)) {
          Object &object = *base->object;
          PointCloud &pointcloud = *id_cast<PointCloud *>(object.data);
          const float4x4 projection = ED_view3d_ob_project_mat_get(vc.rv3d, &object);

          std::optional<pointcloud::FindClosestData> new_closest_elem =
              pointcloud::find_closest_point_to_screen_co(*vc.region,
                                                          pointcloud.positions(),
                                                          projection,
                                                          IndexMask(pointcloud.totpoint),
                                                          float2(mval),
                                                          ED_view3d_select_dist_px(),
                                                          new_closest.elem);
          if (new_closest_elem) {
            new_closest.elem = *new_closest_elem;
            new_closest.pointcloud = &pointcloud;
          }
        }
        return new_closest;
      },
      [](const ClosestPointCloud &a, const ClosestPointCloud &b) {
        return (a.elem.distance_sq < b.elem.distance_sq) ? a : b;
      });

  Array<bool> changed(bases.size(), false);
  if (params.deselect_all || params.sel_op == SEL_OP_SET) {
    threading::parallel_for(bases.index_range(), 1L, [&](const IndexRange range) {
      for (const int i : range) {
        PointCloud &pointcloud = *id_cast<PointCloud *>(bases[i]->object->data);
        if (!pointcloud::has_anything_selected(pointcloud)) {
          continue;
        }

        bke::GSpanAttributeWriter selection = pointcloud::ensure_selection_attribute(
            pointcloud, bke::AttrType::Bool);
        pointcloud::fill_selection_false(selection.span, IndexMask(pointcloud.totpoint));
        selection.finish();

        changed[i] = true;
      }
    });

    for (const int i : bases.index_range()) {
      if (changed[i]) {
        PointCloud &pointcloud = *id_cast<PointCloud *>(bases[i]->object->data);
        /* Use #ID_RECALC_GEOMETRY instead of #ID_RECALC_SELECT because it is handled as a
         * generic attribute for now. */
        DEG_id_tag_update(&pointcloud.id, ID_RECALC_GEOMETRY);
        WM_event_add_notifier(&C, NC_GEOM | ND_DATA, &pointcloud);
      }
    }
  }

  if (!closest.pointcloud) {
    return changed.as_span().contains(true);
  }

  bke::GSpanAttributeWriter selection = pointcloud::ensure_selection_attribute(
      *closest.pointcloud, bke::AttrType::Bool);
  curves::apply_selection_operation_at_index(selection.span, closest.elem.index, params.sel_op);
  selection.finish();

  /* Use #ID_RECALC_GEOMETRY instead of #ID_RECALC_SELECT because it is handled as a
   * generic attribute for now. */
  DEG_id_tag_update(&closest.pointcloud->id, ID_RECALC_GEOMETRY);
  WM_event_add_notifier(&C, NC_GEOM | ND_DATA, closest.pointcloud);

  return true;
}

struct ClosestCurveDataBlock {
  StringRef selection_attribute_name;
  Curves *curves_id = nullptr;
  ed::curves::FindClosestData elem;
};

/**
 * Cursor selection for all Curves objects in edit mode.
 *
 * \returns true if the selection changed.
 */
static bool ed_curves_select_pick(bContext &C, const int mval[2], const SelectPick_Params &params)
{
  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(&C);
  /* Setup view context for argument to callbacks. */
  const ViewContext vc = ED_view3d_viewcontext_init(&C, depsgraph);

  const Vector<Base *> bases = BKE_view_layer_array_from_bases_in_edit_mode_unique_data(
      *vc.bmain, vc.scene, vc.view_layer, vc.v3d);

  Curves &active_curves_id = *id_cast<Curves *>(vc.obedit->data);
  const bke::AttrDomain selection_domain = bke::AttrDomain(active_curves_id.selection_domain);

  const ClosestCurveDataBlock closest = threading::parallel_reduce(
      bases.index_range(),
      1L,
      ClosestCurveDataBlock(),
      [&](const IndexRange range, const ClosestCurveDataBlock &init) {
        ClosestCurveDataBlock new_closest = init;
        for (Base *base : bases.as_span().slice(range)) {
          Object &curves_ob = *base->object;
          Curves &curves_id = *id_cast<Curves *>(curves_ob.data);
          bke::crazyspace::GeometryDeformation deformation =
              bke::crazyspace::get_evaluated_curves_deformation(*vc.depsgraph, curves_ob);
          const bke::CurvesGeometry &curves = curves_id.geometry.wrap();
          const float4x4 projection = ED_view3d_ob_project_mat_get(vc.rv3d, &curves_ob);
          const IndexMask elements(curves.attributes().domain_size(selection_domain));
          const auto range_consumer =
              [&](IndexRange range, Span<float3> positions, StringRef selection_attribute_name) {
                IndexMask mask = elements.slice_content(range);

                std::optional<ed::curves::FindClosestData> new_closest_elem =
                    ed::curves::closest_elem_find_screen_space(vc,
                                                               curves.points_by_curve(),
                                                               positions,
                                                               curves.cyclic(),
                                                               projection,
                                                               mask,
                                                               selection_domain,
                                                               mval,
                                                               new_closest.elem);
                if (new_closest_elem) {
                  new_closest.selection_attribute_name = selection_attribute_name;
                  new_closest.elem = *new_closest_elem;
                  new_closest.curves_id = &curves_id;
                }
              };

          if (selection_domain == bke::AttrDomain::Point) {
            ed::curves::foreach_selectable_point_range(
                curves,
                deformation,
                eHandleDisplay(vc.v3d->overlay.handle_display),
                range_consumer);
          }
          else if (selection_domain == bke::AttrDomain::Curve) {
            ed::curves::foreach_selectable_curve_range(
                curves, deformation, eHandleDisplay::CURVE_HANDLE_NONE, range_consumer);
          };
        }
        return new_closest;
      },
      [](const ClosestCurveDataBlock &a, const ClosestCurveDataBlock &b) {
        return (a.elem.distance_sq < b.elem.distance_sq) ? a : b;
      });

  Array<bool> changed(bases.size(), false);
  if (params.deselect_all || params.sel_op == SEL_OP_SET) {
    threading::parallel_for(bases.index_range(), 1L, [&](const IndexRange range) {
      for (const int i : range) {
        Curves &curves_id = *id_cast<Curves *>(bases[i]->object->data);
        bke::CurvesGeometry &curves = curves_id.geometry.wrap();
        if (!ed::curves::has_anything_selected(curves, selection_domain)) {
          continue;
        }

        ed::curves::foreach_selection_attribute_writer(
            curves, selection_domain, [](bke::GSpanAttributeWriter &selection) {
              ed::curves::fill_selection_false(selection.span);
            });

        changed[i] = true;
      }
    });

    for (const int i : bases.index_range()) {
      if (changed[i]) {
        Curves &curves_id = *id_cast<Curves *>(bases[i]->object->data);
        /* Use #ID_RECALC_GEOMETRY instead of #ID_RECALC_SELECT because it is handled as a
         * generic attribute for now. */
        DEG_id_tag_update(&curves_id.id, ID_RECALC_GEOMETRY);
        WM_event_add_notifier(&C, NC_GEOM | ND_DATA, &curves_id);
      }
    }
  }

  if (!closest.curves_id) {
    return changed.as_span().contains(true);
  }

  if (selection_domain == bke::AttrDomain::Point) {
    bke::GSpanAttributeWriter selection = ed::curves::ensure_selection_attribute(
        closest.curves_id->geometry.wrap(),
        bke::AttrDomain::Point,
        bke::AttrType::Bool,
        closest.selection_attribute_name);
    ed::curves::apply_selection_operation_at_index(
        selection.span, closest.elem.index, params.sel_op);
    selection.finish();
  }
  else if (selection_domain == bke::AttrDomain::Curve) {
    ed::curves::foreach_selection_attribute_writer(
        closest.curves_id->geometry.wrap(),
        bke::AttrDomain::Curve,
        [&](bke::GSpanAttributeWriter &selection) {
          ed::curves::apply_selection_operation_at_index(
              selection.span, closest.elem.index, params.sel_op);
        });
  }

  /* Use #ID_RECALC_GEOMETRY instead of #ID_RECALC_SELECT because it is handled as a
   * generic attribute for now. */
  DEG_id_tag_update(&closest.curves_id->id, ID_RECALC_GEOMETRY);
  WM_event_add_notifier(&C, NC_GEOM | ND_DATA, closest.curves_id);

  return true;
}

struct ClosestGreasePencilDrawing {
  StringRef selection_attribute_name;
  int info_index = -1;
  bke::greasepencil::Drawing *drawing = nullptr;
  ed::curves::FindClosestData elem;
};
