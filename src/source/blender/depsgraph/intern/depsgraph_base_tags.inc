/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

static thread_local const DEGBaseChanges *base_changes = nullptr;

DEGBaseChanges::DEGBaseChanges(ID *scene, ViewLayer *layer, Span<Base *> bases, unsigned int flags)
    : scene(scene), layer(layer), bases(bases), flags(flags), previous_(base_changes)
{
  base_changes = this;
}

DEGBaseChanges::~DEGBaseChanges()
{
  base_changes = previous_;
}

static void note_base_changes(deg::Depsgraph *graph, uint flags, deg::eUpdateSource source)
{
  auto &layer = graph->time_source->layer;
  /* A separate sync and a selection can accumulate the same bits as activation. */
  layer.selection_only &= source == deg::DEG_UPDATE_SOURCE_USER_EDIT &&
                          (flags == ID_RECALC_SELECT ||
                           flags == (ID_RECALC_SELECT | ID_RECALC_SYNC_TO_EVAL));
  layer.tags |= flags;
  if (!base_changes || base_changes->scene != &graph->scene->id ||
      base_changes->layer != graph->view_layer || base_changes->flags != flags ||
      source != deg::DEG_UPDATE_SOURCE_USER_EDIT || !layer.bound)
  {
    layer.unknown = true;
    return;
  }
  layer.transform_restore |= base_changes->transform_restore;
  layer.complete_restore |= base_changes->complete_restore;
  for (Base *base : base_changes->bases) {
    layer.changes.push_back(base);
  }
}
