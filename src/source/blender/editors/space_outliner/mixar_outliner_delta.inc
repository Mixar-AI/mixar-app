/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* WM dirty bits can span several operators. Never infer the changed set from
 * the active object. Unknown producers, overflow and other managers win. */
namespace {
struct SelectionBatch {
  static constexpr int capacity = OUTLINER_SELECTION_LIMIT;
  uint manager = 0;
  uint ids[capacity];
  int size = -1;
};
thread_local SelectionBatch changes;
/* A selection written by one Outliner can change bases seen by another,
 * without a WM sync tag on the originating tree. */
thread_local unsigned long long outliner_generation = 0;

void distribute_selection(SpaceOutliner &space, const wmWindowManager &wm)
{
  auto *idx = space.runtime ? space.runtime->index.get() : nullptr;
  if (!idx || !(wm.outliner_sync_select_dirty & WM_OUTLINER_SYNC_SELECT_FROM_OBJECT)) {
    return;
  }
  if (!idx->synced || changes.size < 0 || changes.manager != wm.id.session_uid ||
      idx->changes.size() + changes.size > SelectionBatch::capacity ||
      !(space.flag & SO_SYNC_SELECT))
  {
    idx->synced = false;
    idx->changes.clear();
    return;
  }
  for (int i = 0; i < changes.size; ++i) {
    idx->changes.append(changes.ids[i]);
  }
}
}  // namespace

void ED_outliner_select_sync_delta(bContext *C, const uint *uids, int count)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  if (!(wm->outliner_sync_select_dirty & WM_OUTLINER_SYNC_SELECT_FROM_OBJECT)) {
    changes.manager = wm->id.session_uid;
    changes.size = 0;
  }
  if (changes.manager != wm->id.session_uid || changes.size < 0 ||
      count > SelectionBatch::capacity - changes.size)
  {
    changes.size = -1;
  }
  else {
    for (int i = 0; i < count; ++i) {
      changes.ids[changes.size++] = uids[i];
    }
  }
  wm->outliner_sync_select_dirty |= WM_OUTLINER_SYNC_SELECT_FROM_OBJECT;
}
