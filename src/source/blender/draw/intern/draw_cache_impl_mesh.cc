/* SPDX-FileCopyrightText: 2017 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup draw
 *
 * \brief Mesh API for render engines
 */

#include <array>
#include <optional>

#include "MEM_guardedalloc.h"

#include "BLI_index_range.hh"
#include "BLI_listbase.hh"
#include "BLI_mixar_draw_retain.hh"
#include "BLI_span.hh"
#include "BLI_string_ref.hh"

#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_userdef_types.h"

#include "BKE_attribute.hh"
#include "BKE_customdata.hh"
#include "BKE_editmesh.hh"
#include "BKE_material.hh"
#include "BKE_mesh.hh"
#include "BKE_object.hh"
#include "BKE_object_deform.h"
#include "BKE_paint.hh"
#include "BKE_paint_bvh.hh"
#include "BKE_subdiv_modifier.hh"

#include "GPU_batch.hh"
#include "GPU_material.hh"

#include "DRW_render.hh"

#include "draw_cache_extract.hh"
#include "draw_cache_inline.hh"
#include "draw_subdivision.hh"

#include "draw_cache_impl.hh" /* own include */
#include "draw_context_private.hh"

#include "mesh_extractors/extract_mesh.hh"

namespace blender::draw {

/* ---------------------------------------------------------------------- */
/** \name Dependencies between buffer and batch
 * \{ */

#define TRIS_PER_MAT_INDEX BUFFER_LEN

static void mesh_batch_cache_clear(MeshBatchCache &cache);

static void discard_buffers(MeshBatchCache &cache,
                            const Span<VBOType> vbos,
                            const Span<IBOType> ibos)
{
  ++draw_retain::batch;
  Set<const void *, 16> buffer_ptrs;
  buffer_ptrs.reserve(vbos.size() + ibos.size());
  FOREACH_MESH_BUFFER_CACHE (cache, mbc) {
    for (const VBOType vbo : vbos) {
      if (const auto *buffer = mbc->buff.vbos.lookup_ptr(vbo)) {
        buffer_ptrs.add(buffer->get());
      }
    }
  }
  FOREACH_MESH_BUFFER_CACHE (cache, mbc) {
    for (const IBOType ibo : ibos) {
      if (const auto *buffer = mbc->buff.ibos.lookup_ptr(ibo)) {
        buffer_ptrs.add(buffer->get());
      }
    }
  }

  const auto batch_contains_data = [&](gpu::Batch &batch) {
    if (buffer_ptrs.contains(batch.elem)) {
      return true;
    }
    if (std::any_of(batch.verts,
                    batch.verts + ARRAY_SIZE(batch.verts),
                    [&](gpu::VertBuf *vbo) { return vbo && buffer_ptrs.contains(vbo); }))
    {
      return true;
    }
    return false;
  };

  for (const int i : IndexRange(MBC_BATCH_LEN)) {
    gpu::Batch *batch = (reinterpret_cast<gpu::Batch **>(&cache.batch))[i];
    if (batch && batch_contains_data(*batch)) {
      GPU_BATCH_DISCARD_SAFE(((gpu::Batch **)&cache.batch)[i]);
      cache.batch_ready &= ~DRWBatchFlag(uint64_t(1u) << i);
    }
  }

  /* MIXAR: Sparse material requests can leave slot zero empty. Check the first
   * populated batch before releasing any shared attribute or subdivision buffers. */
  for (gpu::Batch *batch : cache.surface_per_mat) {
    if (!batch) {
      continue;
    }
    if (batch_contains_data(*batch)) {
      /* The format for all `surface_per_mat` batches is the same, discard them all. */
      for (const int i : cache.surface_per_mat.index_range()) {
        GPU_BATCH_DISCARD_SAFE(cache.surface_per_mat[i]);
      }
      cache.batch_ready &= ~(MBC_SURFACE | MBC_SURFACE_PER_MAT);
    }
    break;
  }

  for (const VBOType vbo : vbos) {
    cache.final.buff.vbos.remove(vbo);
    cache.cage.buff.vbos.remove(vbo);
    cache.uv_cage.buff.vbos.remove(vbo);
  }
  for (const IBOType ibo : ibos) {
    cache.final.buff.ibos.remove(ibo);
    cache.cage.buff.ibos.remove(ibo);
    cache.uv_cage.buff.ibos.remove(ibo);
  }
}

BLI_INLINE void mesh_cd_layers_type_merge(DRW_MeshCDMask *a, const DRW_MeshCDMask &b)
{
  drw_attributes_merge(&a->uv, &b.uv);
  drw_attributes_merge(&a->tan, &b.tan);
  a->orco |= b.orco;
  a->tan_orco |= b.tan_orco;
  a->sculpt_overlays |= b.sculpt_overlays;
  a->edit_uv |= b.edit_uv;
}

static void mesh_cd_calc_edit_uv_layer(const Mesh & /*mesh*/, DRW_MeshCDMask *cd_used)
{
  cd_used->edit_uv = true;
}

static void mesh_cd_calc_active_uv_layer(const Object &object,
                                         const Mesh &mesh,
                                         DRW_MeshCDMask &cd_used)
{
  const Mesh &me_final = editmesh_final_or_this(object, mesh);
  const StringRef active_uv_map = me_final.active_or_default_uv_map_name();
  if (!active_uv_map.is_empty()) {
    cd_used.uv.add_as(active_uv_map);
  }
}

static void mesh_cd_calc_active_mask_uv_layer(const Object &object,
                                              const Mesh &mesh,
                                              DRW_MeshCDMask &cd_used)
{
  const Mesh &me_final = editmesh_final_or_this(object, mesh);
  StringRef name = me_final.stencil_uv_map_attribute;
  if (name.is_empty()) {
    name = mesh.active_uv_map_name();
  }
  if (!name.is_empty()) {
    cd_used.uv.add_as(name);
  }
}

static bool attribute_exists(const Mesh &mesh, const StringRef name)
{
  if (const BMesh *bm = BKE_editmesh_bmesh_get(&mesh)) {
    return bool(BM_data_layer_lookup(*bm, name));
  }
  return mesh.attributes().contains(name);
};

static std::optional<bke::AttributeMetaData> lookup_meta_data(const Mesh &mesh,
                                                              const StringRef name)
{
  if (mesh.runtime->wrapper_type == ME_WRAPPER_TYPE_BMESH) {
    if (const BMesh *bm = BKE_editmesh_bmesh_get(&mesh)) {
      if (const BMDataLayerLookup attr = BM_data_layer_lookup(*bm, name)) {
        return bke::AttributeMetaData{attr.domain, attr.type};
      }
      return std::nullopt;
    }
  }
  return mesh.attributes().lookup_meta_data(name);
}

static void mesh_cd_calc_used_gpu_layers(const Object &object,
                                         const Mesh &mesh,
                                         const Span<const GPUMaterial *> materials,
                                         VectorSet<std::string> *r_attributes,
                                         DRW_MeshCDMask *r_cd_used)
{
  constexpr bke::AttributeMetaData UV_METADATA{bke::AttrDomain::Corner, bke::AttrType::Float2};
  const Mesh &me_final = editmesh_final_or_this(object, mesh);

  for (const GPUMaterial *gpumat : materials) {
    if (gpumat == nullptr) {
      continue;
    }
    ListBaseT<GPUMaterialAttribute> gpu_attrs = GPU_material_attributes(gpumat);
    for (GPUMaterialAttribute &gpu_attr : gpu_attrs) {

      if (gpu_attr.is_default_color) {
        const StringRef default_color_name = me_final.default_color_attribute;
        if (attribute_exists(me_final, default_color_name)) {
          drw_attributes_add_request(r_attributes, default_color_name);
        }
        continue;
      }

      if (gpu_attr.type == CD_ORCO) {
        r_cd_used->orco = true;
        continue;
      }

      StringRef name = gpu_attr.name;

      if (gpu_attr.type == CD_TANGENT) {
        if (name.is_empty()) {
          const StringRef default_name = me_final.default_uv_map_name();
          if (!default_name.is_empty()) {
            name = default_name;
          }
        }
        if (lookup_meta_data(mesh, name) == UV_METADATA) {
          r_cd_used->tan.add(name);
        }
        else {
          r_cd_used->tan_orco = true;
          r_cd_used->orco = true;
        }

        continue;
      }

      if (name.is_empty()) {
        const StringRef default_name = me_final.default_uv_map_name();
        if (!default_name.is_empty()) {
          if (lookup_meta_data(mesh, default_name) == UV_METADATA) {
            r_cd_used->uv.add(default_name);
          }
        }
        continue;
      }

      const std::optional<bke::AttributeMetaData> meta_data = lookup_meta_data(mesh, name);
      if (!meta_data) {
        continue;
      }
      if (meta_data == UV_METADATA) {
        r_cd_used->uv.add(name);
        continue;
      }
      drw_attributes_add_request(r_attributes, name);
    }
  }
}

/** \} */

/* ---------------------------------------------------------------------- */
/** \name Vertex Group Selection
 * \{ */

/** Reset the selection structure, deallocating heap memory as appropriate. */
static void drw_mesh_weight_state_clear(DRW_MeshWeightState *wstate)
{
  MEM_SAFE_DELETE(wstate->defgroup_sel);
  MEM_SAFE_DELETE(wstate->defgroup_locked);
  MEM_SAFE_DELETE(wstate->defgroup_unlocked);

  memset(wstate, 0, sizeof(*wstate));

  wstate->defgroup_active = -1;
}
#include "draw_cache_impl_mesh_weights.inc"
#include "draw_cache_impl_mesh_cache.inc"
#include "draw_cache_impl_mesh_batches.inc"
#include "draw_cache_impl_mesh_create.inc"
