/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

namespace blender {
struct Object;
struct Scene;
struct Main;

void rigidbody_ensure_local_objects(Main &main, Span<Object *> objects);

/* One world, removals only. Removing a body nulls its slot without
 * reordering the array. Constraint endpoints can only be cleared. */
struct RigidBodyRemovals {
  Map<Object *, int> slots;
  Map<Object *, Vector<Object *>> constraints;
  Set<Object *> removed_constraints;
  bool built = false;

  void detach(Main &main, Scene &scene, Object &ob);
};
}  // namespace blender
