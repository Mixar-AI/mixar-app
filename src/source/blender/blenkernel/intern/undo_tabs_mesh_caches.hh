/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <tuple>
#include "BKE_mesh_types.hh"

namespace blender::undo_tabs {

/* An evaluated copy shares the original's lazy caches. A body swap makes
 * a second set of containers even for uncomputed values. Preserve the old
 * sharing only for equal geometry. Exclude normals with borrowed spans,
 * edit state, draw resources and the evaluated mesh itself. */
inline auto mesh_caches(bke::MeshRuntime &r)
{
  return std::tie(r.bounds_cache,
                  r.vert_normals_true_cache,
                  r.face_normals_true_cache,
                  r.loose_verts_cache,
                  r.verts_no_face_cache,
                  r.loose_edges_cache,
                  r.corner_tris_cache.data,
                  r.corner_tri_faces_cache,
                  r.vert_to_face_offset_cache,
                  r.vert_to_face_map_cache,
                  r.vert_to_corner_map_cache,
                  r.corner_to_face_map_cache,
                  r.edge_to_corner_offset_cache,
                  r.edge_to_corner_map_cache,
                  r.bvh_cache_edges,
                  r.bvh_cache_faces,
                  r.bvh_cache_corner_tris,
                  r.bvh_cache_corner_tris_no_hidden,
                  r.bvh_cache_loose_verts,
                  r.bvh_cache_loose_verts_no_hidden,
                  r.bvh_cache_loose_edges,
                  r.bvh_cache_loose_edges_no_hidden,
                  r.bvh_embree_tris_cache,
                  r.bvh_embree_verts_cache,
                  r.bvh_embree_edges_cache,
                  r.max_material_index);
}

inline auto hold_mesh_caches(bke::MeshRuntime &runtime)
{
  return std::apply([](const auto &...cache) { return std::make_tuple(cache...); },
                    mesh_caches(runtime));
}

struct MeshCacheHolds {
  using Caches = decltype(hold_mesh_caches(std::declval<bke::MeshRuntime &>()));
  std::unordered_map<const ID *, Caches> saved;

  void hold(ID &id)
  {
    Mesh &mesh = *id_cast<Mesh *>(&id);
    if (mesh.runtime && !mesh.runtime->edit_mesh) {
      saved.try_emplace(&id, hold_mesh_caches(*mesh.runtime));
    }
  }

  void restore(const ID &id)
  {
    const auto found = saved.find(&id);
    if (found == saved.end()) {
      return;
    }
    auto &runtime = *id_cast<const Mesh *>(&id)->runtime;
    auto slots = mesh_caches(runtime);
    /* Leave data computed by the reader alone. Only rejoin lazy slots.
     * A later dirty tag detaches the shared container normally. */
    auto rejoin = [](auto &to, const auto &from) {
      if (to.is_dirty() && from.is_dirty()) {
        to = from;
      }
    };
    [&]<size_t... I>(std::index_sequence<I...>) {
      (rejoin(std::get<I>(slots), std::get<I>(found->second)), ...);
    }(std::make_index_sequence<std::tuple_size_v<Caches>>{});
    saved.erase(found);
  }
};

}  // namespace blender::undo_tabs
