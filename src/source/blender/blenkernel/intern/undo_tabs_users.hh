/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender {

/* Non-batch walks have no concurrent owner projection. */
static void undo_tabs_fold_users(Main *bmain)
{
  UndoUserFold users;
  ID *id;
  FOREACH_MAIN_ID_BEGIN (bmain, id) {
    users.begin(id);
    if (id->tag & ID_TAG_NO_USER_REFCOUNT || ID_IS_LINKED(id) ||
        !UndoTopology::plain_links<true>(id, [&](void *pointer) {
          if (pointer) {
            users.counted.append(static_cast<ID *>(pointer));
          }
        }))
    {
      users.other.append(id);
    }
  }
  FOREACH_MAIN_ID_END;
  users.finish(bmain);
}

}  // namespace blender
