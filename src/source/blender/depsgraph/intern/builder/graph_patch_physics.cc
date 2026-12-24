/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch.hh"

#include "BKE_collision.h"
#include "BKE_effect.h"

namespace blender::deg::patch {
namespace {

/* Compare two fresh walks in the same Main only. The cache stores raw
 * particle and field pointers, so last update's lists are never reused. */
template<class Cache> bool equal_cache(const Cache *a, const Cache *b)
{
  if (!a || !b)
    return a == b;
  if (a->size() != b->size())
    return false;
  for (auto [key, list] : a->items()) {
    auto *other = b->lookup_ptr(key);
    if (!other)
      return false;
    auto *x = list ? list->first() : nullptr;
    auto *y = *other ? (*other)->first() : nullptr;
    while (x && y) {
      if (x->ob != y->ob)
        return false;
      if constexpr (requires { x->pd; })
        if (x->pd != y->pd || x->psys != y->psys)
          return false;
      x = x->next;
      y = y->next;
    }
    if (x || y)
      return false;
  }
  return true;
}
}  // namespace

bool same_physics(const Depsgraph &a, const Depsgraph &b)
{
  if (!equal_cache(a.physics_relations_effector, b.physics_relations_effector))
    return false;
  for (int i = 0; i < DEG_PHYSICS_COLLISION_NUM; ++i)
    if (!equal_cache(a.physics_relations_collision[i], b.physics_relations_collision[i]))
      return false;
  return true;
}

void exchange_physics(Depsgraph &a, Depsgraph &b)
{
  std::swap(a.physics_relations_effector, b.physics_relations_effector);
  std::swap(a.physics_relations_collision, b.physics_relations_collision);
}

}  // namespace blender::deg::patch
