/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender {

struct Main;
struct wmWindowManager;
struct bContext;

bool WM_snapshot_quit(Main *bmain, wmWindowManager *wm, const char *path);
void WM_snapshot_waiting(wmWindowManager *wm, bool waiting);
bool WM_snapshot_ready(wmWindowManager *wm);
int WM_snapshot_start(wmWindowManager *wm, bContext *C, const char *staging, bool turn);
int WM_snapshot_poll(wmWindowManager *wm, int ticket, bool wait);
void WM_snapshot_finish(wmWindowManager *wm, int ticket, bool filed);

}  // namespace blender
