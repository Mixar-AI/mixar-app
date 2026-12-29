/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

double BLI_time_now_seconds()
{
  assert(false); /* Disabled profiling must not sample the clock. */
  return 0;
}
void BKE_undo_tabs_batch_release_views(Span<ID *> owners)
{
  assert(setups == 1 && swaps == 0);
  assert(owners.size() == 1 && owners.front()->session_uid == uint(edited));
}
