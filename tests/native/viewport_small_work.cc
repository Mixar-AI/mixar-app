/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <array>
#include <cassert>
#include <cstdint>
#include <limits>
#include <vector>

#include "draw/intern/mesh_extractors/mixar_small_mesh.hh"
#include "draw/intern/mixar_pick.hh"
#include "editors/space_outliner/mixar_outliner_rows.hh"
#include "windowmanager/wm_glass_crop.hh"

using namespace blender;
using namespace blender::draw;

struct Rect {
  int l_, t_, r_, b_;
  int getWidth() const { return r_ - l_; }
  int getHeight() const { return b_ - t_; }
};

static void test_pick()
{
  struct Bounds {
    double min[3], max[3];
  };
  using Matrix = std::array<std::array<float, 4>, 4>;
  const Matrix identity{{{1, 0, 0, 0}, {0, 1, 0, 0}, {0, 0, 1, 0}, {0, 0, 0, 1}}};
  const Bounds cube{{-1, -1, -1}, {1, 1, 1}};
  Matrix model = identity, view = identity, projection = identity;
  auto miss = [&](const Bounds &box, bool origin = false) {
    return mixar_pick_miss(box, model, view, projection, 32, 32, 16, origin);
  };
  int submissions = 0;
  for (int i = -15000; i < 15000; ++i) {
    model[3][0] = 5 * i;
    submissions += !miss(cube);
  }
  assert(submissions == 1);
  model = identity;
  const Bounds offset{{3, 3, 3}, {4, 4, 4}};
  assert(miss(offset) && !miss(offset, true));
  model[3][0] = 2.9f;
  assert(!miss(cube));  // Wire guard.
  model[3][0] = 100;
  projection[2][3] = -1;
  assert(!miss(cube));  // Eye plane.
  model[3][2] = -10;
  assert(miss(cube));
  model[0][0] = -90;
  model[1][0] = 12;
  assert(!miss(cube));  // A corner projects into the rect under reflection and shear.
  model[0][0] = std::numeric_limits<float>::quiet_NaN();
  assert(!miss(cube));
  model = identity;
  view[3][0] = 100;
  assert(!miss(Bounds{{1, 2, 3}, {0, 2, 3}}));
}

static void test_rows()
{
  struct Row {
    std::vector<Row> subtree;
    bool expanded = false;
  };
  std::vector<Row> rows(3);
  rows[0].subtree.resize(200);
  rows[1].expanded = true;
  rows[1].subtree.resize(30000);
  int visits = 0;
  std::vector<const Row *> painted;
  auto open = [&](const Row &row) { ++visits; return row.expanded; };
  auto paint = [&](const Row *row, int) { painted.push_back(row); };
  int y = 600040;
  using blender::ed::outliner::mixar_highlight_rows;
  mixar_highlight_rows(rows, y, 20, 599840, 600040, open, paint);
  assert(visits == 13 && painted.size() == 13 && painted[2] == &rows[1].subtree[0]);
  y = 600040;
  painted.clear();
  mixar_highlight_rows(rows, y, 20, 0, 200, open, paint);
  assert(painted.size() == 12 && painted.back() == &rows[2]);
}

int main(int argc, char **argv)
{
  struct Mesh {
    int verts_num, edges_num, corners_num;
  };
  if (argc == 2) {
    const int expected = std::atoi(argv[1]);
    assert(mixar_mesh_test_cutoff() == expected);
    assert(mixar_small_mesh(Mesh{expected, expected, expected}) == (expected > 0));
    assert(!mixar_small_mesh(Mesh{1, 1, expected + 1}));
    assert(!mixar_small_mesh(Mesh{expected + 1, 1, 1}));
    assert(!mixar_small_mesh(Mesh{1, expected + 1, 1}));
    return 0;
  }
  test_pick();
  test_rows();
  assert(mixar_prewarm_mesh(Mesh{2048, 4096, 8192}));
  assert(!mixar_prewarm_mesh(Mesh{1, 8193, 3}));
  assert(!mixar_prewarm_mesh(Mesh{1, 20, 8193}));
  int dispatches = 0;
  for (int i = 0; i < 30000; ++i) {
    if (!mixar_small_mesh(Mesh{8, 12, 24})) {
      dispatches += 2;
    }
  }
  assert(dispatches == 0);
  assert(mixar_small_mesh(Mesh{1024, 1024, 1024}));
  assert(!mixar_small_mesh(Mesh{8, 12, 1025}));
  assert(!mixar_small_mesh(Mesh{1025, 12, 24}));
  assert(!mixar_small_mesh(Mesh{8, 1025, 24}));
  assert(!mixar_small_mesh(Mesh{8, 12, 0}));

  const std::array<uint64_t, 3> packed = {0xffffffff00000000ULL, 0x3ff8007f, 0x80000000};
  const std::array<int, 7> indices = {2, 0, 1, 0, 1, 2, 1};
  const std::vector<std::vector<int>> faces = {{0, 1, 2}, {3, 4, 5, 6}};
  std::array<uint64_t, 9> dst{};
  dst[7] = 123;
  mixar_gather(packed, indices, dst);
  for (int i = 0; i < 7; ++i) {
    assert(dst[i] == packed[indices[i]]);
  }
  assert(dst[7] == 123);
  mixar_scatter(packed, faces, dst);
  for (int i = 0; i < 7; ++i) {
    assert(dst[i] == packed[i >= 3]);
  }
  assert(dst[7] == 123);

  const Rect host = {-1920, -200, 0, 880};
  GlassCrop crop;
  crop.include(host, Rect{20, 0, 320, 50}, 3840, 2160);
  assert(!crop.valid());
  crop.include(host, Rect{-1100, 760, -796, 804}, 3840, 2160);
  assert(crop.valid());
  assert(crop.width() * crop.height() < 3840 * 2160 / 40);
  assert(crop.u(1640) > 0 && crop.u(2248) < 1);
  assert(crop.v(152) > 0 && crop.v(240) < 1);
  int captures = 0;
  for (int i = 0; i < 100; ++i) {
    captures += crop.intersects(0, 2100, 3839, 2159);
  }
  assert(captures == 0);
  assert(crop.intersects(0, 0, 3839, 2159));
  assert(!crop.intersects(crop.right, 0, 3840, 2160));
  crop.include(host, Rect{-2000, -201, -1800, -100}, 3840, 2160);
  assert(crop.x == 0 && crop.top == 2160 && crop.right >= 2248 && crop.y < 152);
}
