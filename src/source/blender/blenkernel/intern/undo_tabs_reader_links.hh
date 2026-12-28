/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside namespace blender with the current partial restore state. */
static bool undo_tabs_links_match(ID &id,
                                  const UndoTabReuse::Membership &index,
                                  const char **reason = nullptr,
                                  const undo_tabs::Cursor *previous = nullptr)
{
  /* A previous restore may have allocated a new address for a referenced
   * ID. Never carry a live link across a removal or a pointer rebind. */
  bNodeTree *tree = id.id_type() == ID_NT ? reinterpret_cast<bNodeTree *>(&id) :
                                           bke::node_tree_from_id(&id);
  bool valid = true;
  auto check = [&](const void *pointer) {
    const auto *ref = static_cast<const ID *>(pointer);
    if (ref && ((g_partial.reuse.library_mismatch &&
                 (ID_IS_LINKED(ref) || ref->id_type() == ID_LI)) ||
                !index.a.matches(*ref) || !index.b.matches(*ref) ||
                (previous && !previous->matches(*ref))))
    {
      valid = false;
      if (UndoProfile::enabled() && std::getenv("MIXAR_UNDO_TRACE_IDS")) {
        std::fprintf(stderr,
                     "UNDO_LINK %u %s -> %u %s live=%d target=%d previous=%d\n",
                     id.session_uid, id.name, ref->session_uid, ref->name,
                     int(index.a.matches(*ref)), int(index.b.matches(*ref)),
                     int(!previous || previous->matches(*ref)));
      }
    }
  };
  const bool plain = !id.asset_data && UndoTopology::plain_links(&id, check);
  if (!plain) {
    BKE_library_foreach_ID_link(
        nullptr,
        &id,
        [&](LibraryIDLinkCallbackData *data) -> int {
          /* node.cc reports the tree's owner and each node's cached
           * owner_tree. Neither is an external edge. Compare the trusted
           * slot and its value BEFORE reading a UID. A stale cache can
           * point to freed storage, or to an unrelated live tree. */
          if (tree && data->self_id == &tree->id && (data->cb_flag & IDWALK_CB_LOOPBACK) &&
              !(data->cb_flag & IDWALK_CB_OVERRIDE_LIBRARY_HIERARCHY_ROOT))
          {
            const ID *expected = data->id_pointer == &tree->owner_id ? &id : &tree->id;
            const ID *ref = *data->id_pointer;
            valid = !ref || ref == expected;
            if (!valid && reason) {
              *reason = data->id_pointer == &tree->owner_id ? "tree owner" : "node owner cache";
            }
            return valid ? IDWALK_RET_NOP : IDWALK_RET_STOP_ITER;
          }
          /* An owning embedded edge has no top-level run. Returning NOP
           * still descends into that ID (lib_query.cc), so its *external*
           * references must pass exactly the same two-index test. The
           * collection parent list is rebuilt by after_liblink, including
           * parents pointing at the Scene's embedded master collection. */
          if (!(data->cb_flag & IDWALK_CB_EMBEDDED) &&
              !(id.id_type() == ID_GR && (data->cb_flag & IDWALK_CB_LOOPBACK)))
          {
            check(*data->id_pointer);
          }
          return valid ? IDWALK_RET_NOP : IDWALK_RET_STOP_ITER;
        },
        nullptr,
        IDWALK_READONLY | IDWALK_INCLUDE_UI);
  }
  return valid;
}
