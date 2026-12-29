/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

enum class UndoPartialDecision { Keep, Restore };
UndoPartialDecision BKE_undo_tabs_partial_decide(uint32_t uid, bool)
{
  const auto owner = BKE_undo_owner_map_lookup(g_partial.step_owners, uid);
  return g_partial.restore.contains(uid) || owner == g_partial.tab ? UndoPartialDecision::Restore :
                                                                  UndoPartialDecision::Keep;
}
