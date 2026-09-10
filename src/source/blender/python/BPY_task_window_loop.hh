/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BPY_task_lifecycle.hh"
#include <functional>
#include <optional>
struct bContext;

struct BPYTaskWindowStep {
  bool handled = false;
  bool frame_ran = false;
  bool completed = false;
  bool failed = false;
  std::optional<int> exit_code;
  BPYTaskContinuation continuation = nullptr;
  std::unique_ptr<BPYTaskNativeAction> action;
};

/** Main-only loop boundary. Attaches Python for control, but updates/clears
 * Blender context only inside a drained frame or after worker finalization.
 * No callback is retained. An exit code is returned only after successful
 * completion/persistence and host release; the caller must replay it before
 * processing another event. Inactive calls leave ordinary frames to WM_main. */
BPYTaskWindowStep BPY_task_window_loop_step(bContext *C,
                                            const std::function<void()> &frame);
/** Main-only admission metadata, including completion/reference cleanup. */
bool BPY_task_window_loop_owned();
/** Emergency blocking drain before native teardown. Main, valid context,
 * outside frames/control callbacks. Normal loop completion is nonblocking. */
void BPY_task_window_loop_shutdown(bContext *C);
