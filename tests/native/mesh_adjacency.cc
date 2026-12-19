// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: GPL-2.0-or-later

/* Link the production extractor and BLI containers with a bounded allocator and an
 * index sink. No GPU context or actual process-wide memory exhaustion required. */
#include "BKE_global.hh"
#include "GPU_index_buffer.hh"
#include "mesh_extractors/extract_mesh.hh"

#include <cstdlib>
#include <vector>

static constexpr size_t budget = 8192;
static int allocations = 0;
static int fail_at = 0;

void *MEM_new_uninitialized_aligned(size_t size, size_t, const char *)
{
  if (++allocations == fail_at || size > budget) {
    return nullptr;
  }
  return malloc(size);
}

void *MEM_new_zeroed(size_t size, const char *)
{
  return calloc(1, size);
}

void MEM_delete_void(void *ptr)
{
  free(ptr);
}

namespace blender {
Global G;
static std::vector<int3> triangles;
static uint lines;

Span<int3> Mesh::corner_tris() const
{
  return triangles;
}

void GPU_indexbuf_init(GPUIndexBufBuilder *b, GPUPrimType, uint n, uint v)
{
  b->max_index_len = n * 4;
  b->max_allowed_index = v - 1;
  b->index_len = 0;
  b->data = static_cast<uint *>(MEM_new_uninitialized_aligned(n * 4 * sizeof(uint), 4, ""));
}

void GPU_indexbuf_add_line_adj_verts(GPUIndexBufBuilder *b, uint a, uint c, uint d, uint e)
{
  for (uint index : {a, c, d, e}) {
    if (index > b->max_allowed_index || b->index_len >= b->max_index_len) {
      abort();
    }
    b->data[b->index_len++] = index;
  }
}

gpu::IndexBuf *GPU_indexbuf_build(GPUIndexBufBuilder *b)
{
  lines = b->index_len / 4;
  free(b->data);
  return nullptr;
}

void GPU_indexbuf_discard(gpu::IndexBuf *) {}

static void check(const draw::MeshRenderData &mr, int failure, uint expected, bool closed = false)
{
  allocations = 0;
  fail_at = failure;
  lines = UINT_MAX;
  bool manifold = !closed;
  draw::extract_lines_adjacency(mr, manifold);
  if (manifold != closed || lines != expected) {
    abort();
  }
}
}  // namespace blender

int main()
{
  using namespace blender;
  G.debug_value = 2230;
  /* 208 keys fit 512 slots (8192 bytes). Reserving 384 face sides needs 1024 slots. */
  constexpr int n = 8;
  Mesh mesh{};
  draw::MeshRenderData mr{};
  mr.mesh = &mesh;
  mr.extract_type = draw::MeshExtractType::Mesh;
  mr.verts_num = (n + 1) * (n + 1);
  mr.edges_num = 3 * n * n + 2 * n;
  mr.faces_num = mr.corner_tris_num = 2 * n * n;
  mr.corners_num = 6 * n * n;
  std::vector<int> offsets(mr.faces_num + 1), corners(mr.corners_num);
  for (int f = 0; f < mr.faces_num; f++) {
    const int i = 3 * f;
    const int a = f / 2 + f / (2 * n);
    offsets[f] = i;
    triangles.emplace_back(i, i + 1, i + 2);
    corners[i] = a;
    corners[i + 1] = a + (f % 2 ? n + 2 : 1);
    corners[i + 2] = a + (f % 2 ? n + 1 : n + 2);
  }
  offsets.back() = mr.corners_num;
  mr.faces = OffsetIndices<int>(Span<int>(offsets.data(), offsets.size()));
  mr.corner_verts = {corners.data(), mr.corners_num};
  check(mr, 0, 208);
  /* Deny slots, corner scratch, then index storage. */
  for (int i : {1, 2, 3}) {
    check(mr, i, 0);
  }
  check(mr, 0, 208);
  /* Same winding needs two lines for one key. A third user cannot add a line. */
  const auto check_faces = [&](std::vector<int> indices, int edges, uint count, bool closed) {
    mr.verts_num = 5;
    mr.edges_num = edges;
    mr.corners_num = int(indices.size());
    mr.corner_tris_num = mr.faces_num = mr.corners_num / 3;
    mr.faces = OffsetIndices<int>(Span<int>(offsets.data(), mr.faces_num + 1));
    mr.corner_verts = {indices.data(), mr.corners_num};
    triangles.resize(mr.faces_num);
    for (int i = 0; i < mr.faces_num; i++) {
      triangles[i] = {3 * i, 3 * i + 1, 3 * i + 2};
    }
    check(mr, 0, count, closed);
  };
  check_faces({0, 1, 2, 0, 1, 3}, 5, 6, false);
  check_faces({0, 1, 2, 1, 0, 3, 0, 1, 4}, 7, 7, false);
  check_faces({0, 2, 1, 0, 1, 3, 1, 2, 3, 2, 0, 3}, 6, 6, true);

  /* Too many indices for the builder. No large allocation may be attempted. */
  mr.faces_num = mr.corner_tris_num = 357913942;
  mr.corners_num = 3 * mr.faces_num;
  check(mr, 0, 0);
  return allocations != 1;
}
