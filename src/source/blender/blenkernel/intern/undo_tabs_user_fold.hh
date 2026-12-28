/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender {

/* lib_id.cc::BKE_main_id_refcount_recompute at the final linked boundary.
 * Start from fake/virtual users even on a cache hit (user_clear is not
 * serialized). Apply counted occurrences only after initializing all IDs. */
struct UndoUserFold {
  Vector<ID *> counted, ensured, other;

  void begin(ID *id)
  {
    id->us = ID_FAKE_USERS(id);
    if (id->tag & ID_TAG_EXTRAUSER) {
      id->tag &= ~(ID_TAG_EXTRAUSER | ID_TAG_EXTRAUSER_SET);
      id_us_ensure_real(id);
    }
    if (ELEM(id->id_type(), ID_SCE, ID_WM, ID_WS)) {
      id_us_ensure_real(id);
    }
  }

  void finish(Main *bmain)
  {
    for (ID *target : counted) {
      id_us_plus_no_lib(target);
    }
    for (ID *target : ensured) {
      id_us_ensure_real(target);
    }
    for (ID *owner : other) {
      BKE_library_foreach_ID_link(
          bmain,
          owner,
          [](LibraryIDLinkCallbackData *data) -> int {
            if (ID *target = *data->id_pointer) {
              if (data->cb_flag & IDWALK_CB_USER) {
                id_us_plus_no_lib(target);
              }
              if (data->cb_flag & IDWALK_CB_USER_ONE) {
                id_us_ensure_real(target);
              }
            }
            return IDWALK_RET_NOP;
          },
          nullptr,
          IDWALK_READONLY | IDWALK_INCLUDE_UI);
    }
  }
};

}  // namespace blender
