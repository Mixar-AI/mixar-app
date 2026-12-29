/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "graph_patch.hh"

namespace blender {
struct Collection;
namespace deg::patch {

/* Property links dispatch at the same point as build_idproperties. They discover roots,
 * but do not create owner -> target operation edges. */
class PropertyWalk {
  int depth = 0;
  uint32_t visits = 0;
  bool &context_visible;
  Set<ID *> revisited;
  virtual void target(ID &id) = 0;
  virtual int object(Object &ob, int base, int depth, bool visible) = 0;
  void walk(ID &owner, IDProperty *root, IDProperty &prop, const PropertyPath *parent, int index);

 protected:
  const Snapshot *previous;
  Snapshot &s;
  PropertyWalk(Snapshot &snapshot, bool &visible, const Snapshot *old)
      : context_visible(visible), previous(old), s(snapshot)
  {
  }
  int push(ID &id, Kind kind, const void *data = nullptr, const void *parent = nullptr);
  void properties(ID &id);
  void property(ID &id, IDProperty *prop);
  void layers(LayerCollection &layer, ID *parent);
  void collection(Collection &c, bool shallow, bool parent_visible);

 public:
  const char *error = nullptr;
};
}  // namespace deg::patch
}  // namespace blender
