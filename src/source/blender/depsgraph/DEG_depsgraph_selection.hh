/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_span.hh"

namespace blender {
struct ID;
struct Base;
struct ViewLayer;

/* Describe exactly one upcoming scene tag. The ordinary tag still handles notification,
 * undo and every graph. Null layer means that the caller cannot enumerate the edits. */
struct DEGBaseChanges {
  ID *scene;
  ViewLayer *layer;
  Span<Base *> bases;
  unsigned int flags;
  bool transform_restore = false;
  DEGBaseChanges(ID *scene, ViewLayer *layer, Span<Base *> bases, unsigned int flags);
  ~DEGBaseChanges();
  DEGBaseChanges(const DEGBaseChanges &) = delete;
  DEGBaseChanges &operator=(const DEGBaseChanges &) = delete;

 private:
  const DEGBaseChanges *previous_;
};
}  // namespace blender
