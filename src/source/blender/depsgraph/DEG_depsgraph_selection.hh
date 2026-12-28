/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_span.hh"

namespace blender {
struct Depsgraph;
struct ID;
bool DEG_relations_pending(const Depsgraph *graph);
/* Compare the retained evaluated layer with the linked viewport after graph restoration. */
void DEG_undo_reader_layer(Depsgraph *graph);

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
  /* The undo plan compared all layer inputs, even on a mixed flush. */
  bool complete_restore = false;
  DEGBaseChanges(ID *scene, ViewLayer *layer, Span<Base *> bases, unsigned int flags);
  ~DEGBaseChanges();
  DEGBaseChanges(const DEGBaseChanges &) = delete;
  DEGBaseChanges &operator=(const DEGBaseChanges &) = delete;

 private:
  const DEGBaseChanges *previous_;
};
}  // namespace blender
