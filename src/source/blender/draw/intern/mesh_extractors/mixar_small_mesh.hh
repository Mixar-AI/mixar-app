/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <charconv>
#include <cstdlib>
#include <string_view>
#include <system_error>

namespace blender::draw {

/* 12 KiB of positions or 8 KiB of packed normals at the default cutoff.
 * A contiguous CPU copy avoids a bind and dispatch for each tiny mesh.
 * Cap the other domains too: a few faces can have millions of loose edges. */
inline constexpr int mixar_mesh_corner_cutoff = 1024;

inline int mixar_mesh_test_cutoff()
{
  /* Process-wide so all extractors agree, including on workers. */
  static const int cutoff = [] {
    if (const char *value = std::getenv("MIXAR_TEST_MESH_CORNER_CUTOFF")) {
      const std::string_view text(value);
      const char *end = value + text.size();
      int limit = 0;
      const auto result = std::from_chars(value, end, limit);
      if (result.ec == std::errc{} && result.ptr == end && limit >= 0 && limit <= 65536) {
        return limit;
      }
    }
    return mixar_mesh_corner_cutoff;
  }();
  return cutoff;
}

template<typename MeshT> inline bool mixar_small_mesh(const MeshT &mesh)
{
  const int limit = mixar_mesh_test_cutoff();
  return mesh.corners_num > 0 && mesh.corners_num <= limit && mesh.verts_num <= limit &&
         mesh.edges_num <= limit;
}

/* Topology is needed on either side of the GPU crossover. Bound worker
 * scratch and avoid nested parallelism on large domains. A full 128-item
 * run contains at most 1M corners, irrespective of the test override. */
template<typename MeshT> inline bool mixar_prewarm_mesh(const MeshT &mesh)
{
  constexpr int limit = 8192;
  return mesh.corners_num > 0 && mesh.corners_num <= limit && mesh.verts_num <= limit &&
         mesh.edges_num <= limit;
}

/* Copy the same packed elements as the SSBO kernels, including normal W and
 * any quantization by the existing converters. The loose tail is separate. */
template<typename Src, typename Indices, typename Dst>
inline void mixar_gather(const Src &src, const Indices &indices, Dst &&dst)
{
  for (int i = 0; i < indices.size(); ++i) {
    dst[i] = src[indices[i]];
  }
}

template<typename Src, typename Faces, typename Dst>
inline void mixar_scatter(const Src &src, const Faces &faces, Dst &&dst)
{
  for (int i = 0; i < faces.size(); ++i) {
    for (const int corner : faces[i]) {
      dst[corner] = src[i];
    }
  }
}

}  // namespace blender::draw
