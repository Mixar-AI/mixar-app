/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

static void undo_tabs_finish_reader_tags(UndoTabReuse &reuse, const uint32_t tab)
{
  if (!reuse.deferred_equal) {
    return;
  }
  for (const auto [uid, id] : reuse.walk.entries) {
    if (reuse.checked_runs.contains(uid) || id->recalc_after_undo_push || id->override_library ||
        ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) || BKE_undo_owner_map_lookup(reuse.live_map, uid) != tab)
    {
      continue;
    }
    reuse.equal_ids.add(uid);
    if (id->id_type() == ID_ME && !id->recalc && !id->recalc_up_to_undo_push) {
      reuse.clean_meshes.add(uid);
    }
  }
  reuse.deferred_equal = false;
}
