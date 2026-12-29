/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Compare a series of sparse incidence changes to a fresh enumeration.
 * A member can be in several collections, each on either or both paths. */
#include "graph_patch_diff.hh"

#include <array>
#include <cassert>
#include <random>
#include <set>
#include <utility>
#include <vector>

using namespace blender::deg::patch;

namespace {
constexpr int objects = 12, collections = 6, total = objects + collections;
using Pair = std::pair<int, int>;
using Matrix = std::array<std::array<CollectionCounts, total>, total>;
struct Scene {
  std::array<Shape, objects> rows{};
  std::vector<Pair> memberships, extra_deep, children, hierarchy;
  Matrix stock{};
};
struct Inputs {
  bool layer[collections]{}, deep[collections]{};
  bool member[objects][collections]{};
  int child[collections][collections]{};
};

void compare(const Matrix &got, const Matrix &expected)
{
  for (int a = 0; a < total; ++a)
    for (int b = 0; b < total; ++b) {
      const auto &x = got[a][b], &y = expected[a][b];
      assert(x.member == y.member && x.geometry == y.geometry && x.hierarchy == y.hierarchy);
    }
}
}  // namespace

int main()
{
  std::mt19937 rng(73);
  int ids[total];
  for (int i = 0; i < total; ++i)
    ids[i] = i;
  Inputs state;
  Scene before;
  Matrix patched{};
  for (int trial = 0; trial < 10000; ++trial) {
    const int c = rng() % collections, m = rng() % objects;
    switch (rng() % 4) {
      case 0:
        state.layer[c] ^= true;
        break;
      case 1:
        state.deep[c] ^= true;
        break;
      case 2:
        state.member[m][c] ^= true;
        break;
      default:
        state.child[c][rng() % collections] = rng() % 4;
    }

    Scene now;
    for (int k = 0; k < collections; ++k) {
      const int owner = objects + k;
      for (int i = 0; i < objects; ++i) {
        if (!state.member[i][k])
          continue;
        auto &row = now.rows[i];
        if (state.layer[k]) {
          ++now.stock[i][owner].member;
          if (!row.collection)
            row.collection = &ids[owner];
          else
            now.memberships.emplace_back(i, owner);
        }
        if (state.deep[k]) {
          ++now.stock[i][owner].member;
          ++now.stock[i][owner].geometry;
          if (!row.deep)
            row.deep = &ids[owner];
          else
            now.extra_deep.emplace_back(i, owner);
        }
      }
      for (int j = k + 1; j < collections; ++j) {
        const int child = objects + j;
        for (int n = 0; n < state.child[k][j]; ++n) {
          if (state.layer[k] && state.layer[j]) {
            now.stock[child][owner].hierarchy = 1;
            now.hierarchy.emplace_back(child, owner);
          }
          if (state.deep[k]) {
            ++now.stock[child][owner].geometry;
            now.children.emplace_back(owner, child);
          }
        }
      }
    }

    /* detach() severs all incidences of a replaced object before append. */
    const int cut = trial % 3 ? -1 : m;
    if (cut >= 0)
      patched[cut] = {};
    for (int i = 0; i < objects; ++i) {
      const auto &old = before.rows[i], &next = now.rows[i];
      if (i != cut && old.collection == next.collection && old.deep == next.deep)
        continue;
      auto lookup = [&](const void *id) -> CollectionCounts & {
        return patched[i][*static_cast<const int *>(id)];
      };
      if (i != cut)
        count_primary(old, -1, lookup);
      count_primary(next, 1, lookup);
    }
    for (int sign : {-1, 1}) {
      std::set<Pair> seen;
      count_secondary(
          sign < 0 ? before : now,
          sign,
          [&](Pair edge) -> CollectionCounts * {
            return sign < 0 && edge.first == cut ? nullptr : &patched[edge.first][edge.second];
          },
          [&](Pair pair) { return seen.insert(pair).second; });
    }
    compare(patched, now.stock);
    before = std::move(now);
  }
}
