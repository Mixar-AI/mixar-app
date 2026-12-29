/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Only the source may carry a stale pose marker. No edit buffer,
 * deleted rig, remapped data, or destination mode can use this path. */
template<class Reuse, class Objects>
static bool undo_tabs_finished_pose(const Reuse &reuse,
                                    const Objects &objects,
                                    uint32_t uid,
                                    uint32_t before,
                                    bool destination_mode)
{
  if (before != uint32_t(OB_MODE_POSE) || destination_mode || !reuse.walk.sessions.is_empty() ||
      !reuse.ready || !reuse.batch_layer || !reuse.adjacent || (!reuse.membership && !reuse.aligned))
    return false;
  for (const auto &ob : objects) {
    if (ob.id.session_uid == uid)
      return ob.type == OB_ARMATURE && ob.data && ob.mode == OB_MODE_OBJECT &&
             !BKE_object_is_in_editmode(&ob) &&
             (!reuse.membership || (reuse.membership->a.matches(ob.id) &&
                                    reuse.membership->b.matches(ob.id) &&
                                    reuse.membership->a.matches(*ob.data) &&
                                    reuse.membership->b.matches(*ob.data)));
  }
  return false;
}
