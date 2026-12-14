/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdio>

#include "BKE_global.hh"
#include "BLI_mempool_reserve.hh"
#include "DNA_mesh_types.h"
#include "bmesh.hh"

#ifdef _WIN32
#  include "BLI_winstuff.hh"
#endif

namespace blender {

/** BM_mesh_bm_from_me creates at most one element per source vertex, edge,
 * face and corner. Stage every pool before mutating any of them. */
inline bool BM_mesh_conversion_reserve(BMesh &bm, const Mesh &mesh)
{
  MempoolReservation verts(bm.vpool), edges(bm.epool), faces(bm.fpool), loops(bm.lpool);
  /* QA: fail a late chunk after earlier reservations have succeeded. */
  const bool qa = (G.f & G_FLAG_EVENT_SIMULATE) != 0;
  if (!verts.prepare(mesh.verts_num) || !edges.prepare(mesh.edges_num) ||
      !faces.prepare(mesh.faces_num, qa && G.debug_value == 12227) ||
      !loops.prepare(mesh.corners_num, qa && G.debug_value == 2227))
  {
    std::fprintf(stderr,
                 "BMesh reservation failed (vertices=%d edges=%d faces=%d corners=%d)\n",
                 mesh.verts_num,
                 mesh.edges_num,
                 mesh.faces_num,
                 mesh.corners_num);
    return false;
  }
#ifdef _WIN32
  /* The conversion also keeps vertex and edge pointer tables alive together.
   * Do not consume their remaining commit budget with the staged chunks.
   * Physical free RAM alone would ignore reclaimable pages and the page file. */
  const uint64_t tables = (uint64_t(mesh.verts_num) + uint64_t(mesh.edges_num)) * sizeof(void *);
  MEMORYSTATUSEX status{};
  status.dwLength = sizeof(status);
  if (GlobalMemoryStatusEx(&status) && status.ullAvailPageFile < tables) {
    std::fprintf(stderr,
                 "BMesh conversion needs %llu bytes for tables, %llu bytes available\n",
                 static_cast<unsigned long long>(tables),
                 static_cast<unsigned long long>(status.ullAvailPageFile));
    return false;
  }
#endif
  verts.commit();
  edges.commit();
  faces.commit();
  loops.commit();
  return true;
}

}  // namespace blender
