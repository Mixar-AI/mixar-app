/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spinfo
 */

#include <algorithm>
#include <cstdio>
#include <cstring>

#include <fmt/format.h>

#include "MEM_guardedalloc.h"

#include "DNA_armature_types.h"
#include "DNA_curve_types.h"
#include "DNA_grease_pencil_types.h"
#include "DNA_lattice_types.h"
#include "DNA_mesh_types.h"
#include "DNA_meta_types.h"
#include "DNA_pointcloud_types.h"
#include "DNA_scene_types.h"
#include "DNA_space_enums.h"
#include "DNA_windowmanager_types.h"

#include "BLF_api.hh"

#include "BLI_array_utils.hh"
#include "BLI_enum_flags.hh"
#include "BLI_listbase.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_set.hh"
#include "BLI_span.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BLI_timecode.hh"

#include "BLT_translation.hh"

#include "BKE_action.hh"
#include "BKE_armature.hh"
#include "BKE_blender_version.h"
#include "BKE_curve.hh"
#include "BKE_curves.hh"
#include "BKE_editmesh.hh"
#include "BKE_grease_pencil.hh"
#include "BKE_key.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_mesh.hh"
#include "BKE_object.hh"
#include "BKE_paint.hh"
#include "BKE_paint_bvh.hh"
#include "BKE_scene.hh"
#include "BKE_subdiv_ccg.hh"
#include "BKE_subdiv_modifier.hh"

#include "DEG_depsgraph_query.hh"

#include "ED_info.hh"

#include "WM_api.hh"
#include "WM_stall_monitor.hh"

#include "GPU_capabilities.hh"

namespace blender {

/**
 * Due to their implementation, certain modes (i.e. mesh painting & sculpting) typically only work
 * on a single object at a time, switching between them as necessary, the `active` elements here
 * are intended there to distinguish between other modes, and selection where necessary.
 */
struct SceneStats {
  uint64_t totvert, totvertsel, totvertactive;
  uint64_t totedge, totedgesel;
  uint64_t totface, totfacesel, totfaceactive;
  uint64_t totbone, totbonesel;
  uint64_t totobj, totobjsel;
  uint64_t totlamp, totlampsel;
  uint64_t tottri, tottrisel, tottriactive;
  uint64_t totgplayer, totgpframe, totgpstroke;
  uint64_t totpoints, totpointsel;
  uint64_t totcurves, totcurvesel;
};

struct SceneStatsFmt {
  /* Totals */
  char totvert[BLI_STR_FORMAT_UINT64_GROUPED_SIZE], totvertsel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE],
      totvertactive[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totface[BLI_STR_FORMAT_UINT64_GROUPED_SIZE], totfacesel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totedge[BLI_STR_FORMAT_UINT64_GROUPED_SIZE], totedgesel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE],
      totfaceactive[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totbone[BLI_STR_FORMAT_UINT64_GROUPED_SIZE], totbonesel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totobj[BLI_STR_FORMAT_UINT64_GROUPED_SIZE], totobjsel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totlamp[BLI_STR_FORMAT_UINT64_GROUPED_SIZE], totlampsel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char tottri[BLI_STR_FORMAT_UINT64_GROUPED_SIZE], tottrisel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE],
      tottriactive[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totgplayer[BLI_STR_FORMAT_UINT64_GROUPED_SIZE],
      totgpframe[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totgpstroke[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totpoints[BLI_STR_FORMAT_UINT64_GROUPED_SIZE],
      totpointsel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
  char totcurves[BLI_STR_FORMAT_UINT64_GROUPED_SIZE],
      totcurvesel[BLI_STR_FORMAT_UINT64_GROUPED_SIZE];
};

static bool stats_mesheval(const Mesh *mesh_eval, bool is_selected, SceneStats *stats)
{
  if (mesh_eval == nullptr) {
    return false;
  }

  int totvert, totedge, totface, totloop;

  /* Get multires stats. */
  if (const std::unique_ptr<SubdivCCG> &subdiv_ccg = mesh_eval->runtime->subdiv_ccg) {
    BKE_subdiv_ccg_topology_counters(*subdiv_ccg, totvert, totedge, totface, totloop);
  }
  else {
    /* Get CPU subdivided mesh if it exists. */
    const SubsurfRuntimeData *subsurf_runtime_data = nullptr;
    if (mesh_eval->runtime->mesh_eval) {
      mesh_eval = mesh_eval->runtime->mesh_eval;
    }
    else {
      subsurf_runtime_data = mesh_eval->runtime->subsurf_runtime_data;
    }

    /* Get GPU subdivision stats if they exist. If there is no 3D viewport or the mesh is
     * hidden it will not be subdivided, fall back to unsubdivided in that case. */
    if (subsurf_runtime_data && subsurf_runtime_data->has_gpu_subdiv &&
        subsurf_runtime_data->stats_totvert)
    {
      totvert = subsurf_runtime_data->stats_totvert;
      totedge = subsurf_runtime_data->stats_totedge;
      totface = subsurf_runtime_data->stats_faces_num;
      totloop = subsurf_runtime_data->stats_totloop;
    }
    else {
      totvert = mesh_eval->verts_num;
      totedge = mesh_eval->edges_num;
      totface = mesh_eval->faces_num;
      totloop = mesh_eval->corners_num;
    }
  }

  stats->totvert += totvert;
  stats->totedge += totedge;
  stats->totface += totface;

  const int tottri = poly_to_tri_count(totface, totloop);
  stats->tottri += tottri;

  if (is_selected) {
    stats->totvertsel += totvert;
    stats->totedgesel += totedge;
    stats->totfacesel += totface;
    stats->tottrisel += tottri;
  }
  return true;
}

static void stats_object(Object *ob,
                         const View3D *v3d_local,
                         SceneStats *stats,
                         Set<const Mesh *> &objects_gset)
{
  if ((ob->base_flag & BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT) == 0) {
    return;
  }

  if (v3d_local && !BKE_object_is_visible_in_viewport(v3d_local, ob)) {
    return;
  }

  const bool is_selected = (ob->base_flag & BASE_SELECTED) != 0;

  stats->totobj++;
  if (is_selected) {
    stats->totobjsel++;
  }

  switch (ob->type) {
    case OB_MESH: {
      /* we assume evaluated mesh is already built, this strictly does stats now. */
      const Mesh *mesh_eval = BKE_object_get_evaluated_mesh_no_subsurf(ob);
      if (!objects_gset.add(mesh_eval)) {
        break;
      }
      stats_mesheval(mesh_eval, is_selected, stats);
      break;
    }
    case OB_LAMP:
      stats->totlamp++;
      if (is_selected) {
        stats->totlampsel++;
      }
      break;
    case OB_GREASE_PENCIL: {
      if (!is_selected) {
        break;
      }

      const GreasePencil *grease_pencil = id_cast<GreasePencil *>(ob->data);

      for (const GreasePencilDrawingBase *drawing_base : grease_pencil->drawings()) {
        const GreasePencilDrawing *drawing = reinterpret_cast<const GreasePencilDrawing *>(
            drawing_base);
        const bke::CurvesGeometry &curves = drawing->wrap().strokes();

        stats->totpoints += curves.points_num();
        stats->totgpstroke += curves.curves_num();
      }

      for (const bke::greasepencil::Layer *layer : grease_pencil->layers()) {
        stats->totgpframe += layer->frames().size();
      }

      stats->totgplayer += grease_pencil->layers().size();
      break;
    }
    case OB_CURVES: {
      const Curves &curves_id = *id_cast<Curves *>(ob->data);
      const bke::CurvesGeometry &curves = curves_id.geometry.wrap();
      stats->totpoints += curves.points_num();
      break;
    }
    case OB_POINTCLOUD:
    case OB_VOLUME: {
      break;
    }
    default:
      break;
  }
}

static void stats_object_edit(Object *obedit, SceneStats *stats)
{
  if (obedit->type == OB_MESH) {
    const BMesh *bm = BKE_editmesh_bmesh_get(obedit);

    stats->totvert += bm->totvert;
    stats->totvertsel += bm->totvertsel;

    stats->totedge += bm->totedge;
    stats->totedgesel += bm->totedgesel;

    stats->totface += bm->totface;
    stats->totfacesel += bm->totfacesel;

    stats->tottri += poly_to_tri_count(bm->totface, bm->totloop);
  }
  else if (obedit->type == OB_ARMATURE) {
    /* Armature Edit */
    bArmature *arm = id_cast<bArmature *>(obedit->data);

    for (EditBone &ebo : *arm->edbo) {
      stats->totbone++;

      if ((ebo.flag & BONE_CONNECTED) && ebo.parent) {
        stats->totvert--;
      }

      if (ebo.flag & BONE_TIPSEL) {
        stats->totvertsel++;
      }
      if (ebo.flag & BONE_ROOTSEL) {
        stats->totvertsel++;
      }

      if (ebo.flag & BONE_SELECTED) {
        stats->totbonesel++;
      }

      /* if this is a connected child and its parent is being moved, remove our root */
      if ((ebo.flag & BONE_CONNECTED) && (ebo.flag & BONE_ROOTSEL) && ebo.parent &&
          (ebo.parent->flag & BONE_TIPSEL))
      {
        stats->totvertsel--;
      }

      stats->totvert += 2;
    }
  }
  else if (ELEM(obedit->type, OB_CURVES_LEGACY, OB_SURF)) { /* OB_FONT has no cu->editnurb */
    /* Curve Edit */
    Curve *cu = id_cast<Curve *>(obedit->data);
    BezTriple *bezt;
    BPoint *bp;
    int a;
    ListBaseT<Nurb> *nurbs = BKE_curve_editNurbs_get(cu);

    for (Nurb &nu : *nurbs) {
      int selection_count = stats->totpointsel;
      if (nu.type == CU_BEZIER) {
        bezt = nu.bezt;
        a = nu.pntsu;
        while (a--) {
          stats->totpoints += 3;
          if (bezt->f1 & SELECT) {
            stats->totpointsel++;
          }
          if (bezt->f2 & SELECT) {
            stats->totpointsel++;
          }
          if (bezt->f3 & SELECT) {
            stats->totpointsel++;
          }
          bezt++;
        }
        selection_count = (stats->totpointsel - selection_count) == (nu.pntsu * 3);
      }
      else {
        bp = nu.bp;
        a = nu.pntsu * nu.pntsv;
        while (a--) {
          stats->totpoints++;
          if (bp->f1 & SELECT) {
            stats->totpointsel++;
          }
          bp++;
        }
        selection_count = (stats->totpointsel - selection_count) == (nu.pntsu * nu.pntsv);
      }
      stats->totcurves++;
      stats->totcurvesel += selection_count;
    }
  }
  else if (obedit->type == OB_MBALL) {
    /* MetaBall Edit */
    MetaBall *mball = id_cast<MetaBall *>(obedit->data);

    for (MetaElem &ml : *mball->editelems) {
      stats->totvert++;
      if (ml.flag & SELECT) {
        stats->totvertsel++;
      }
    }
  }
  else if (obedit->type == OB_LATTICE) {
    /* Lattice Edit */
    Lattice *lt = id_cast<Lattice *>(obedit->data);
    Lattice *editlatt = lt->editlatt->latt;
    BPoint *bp;
    int a;

    bp = editlatt->def;

    a = editlatt->pntsu * editlatt->pntsv * editlatt->pntsw;
    while (a--) {
      stats->totvert++;
      if (bp->f1 & SELECT) {
        stats->totvertsel++;
      }
      bp++;
    }
  }
  else if (obedit->type == OB_CURVES) {
    const Curves &curves_id = *id_cast<Curves *>(obedit->data);
    const bke::CurvesGeometry &curves = curves_id.geometry.wrap();
    if (const bke::AttributeReader selection = curves.attributes().lookup<bool>(".selection")) {
      const OffsetIndices points_by_curve = curves.points_by_curve();
      struct SelectionCounts {
        int point;
        int curve;
      };
      const SelectionCounts counts = threading::parallel_reduce(
          points_by_curve.index_range(),
          2048,
          SelectionCounts{0, 0},
          [&](const IndexRange range, SelectionCounts value) {
            for (const int curve : range) {
              if (selection.domain == bke::AttrDomain::Point) {
                const int selected_points = array_utils::count_booleans(*selection,
                                                                        points_by_curve[curve]);
                value.point += selected_points;
                value.curve += (selected_points > 0);
              }
              else {
                const bool selected = selection.varray[curve];
                value.point += selected ? points_by_curve[curve].size() : 0;
                value.curve += selected;
              }
            }
            return value;
          },
          [&](const SelectionCounts &a, const SelectionCounts &b) {
            return SelectionCounts{a.point + b.point, a.curve + b.curve};
          });
      stats->totpointsel += counts.point;
      stats->totcurvesel += counts.curve;
    }
    else {
      stats->totpointsel += curves.points_num();
      stats->totcurvesel += curves.curves_num();
    }

    stats->totpoints += curves.points_num();
    stats->totcurves += curves.curves_num();
  }
  else if (obedit->type == OB_POINTCLOUD) {
    PointCloud &pointcloud = *id_cast<PointCloud *>(obedit->data);
    const VArray<bool> selection = *pointcloud.attributes().lookup_or_default<bool>(
        ".selection", bke::AttrDomain::Point, true);
    stats->totvertsel = array_utils::count_booleans(selection);
    stats->totpoints = pointcloud.totpoint;
  }
}
#include "info_stats_update.inc"
#include "info_stats_display.inc"
