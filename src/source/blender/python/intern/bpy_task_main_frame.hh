/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_mixar_native_access.hh"
#include <functional>

/** Main-only frame ownership for a native scheduler. poll never waits for
 * worker leaves. A successful poll holds exclusive native access and a Main
 * RNA grant through the entire callback. The caller must bound that callback.
 *
 * WM_main uses this through the native window-loop bridge. Lifecycle and session
 * destruction must occur outside frames; source control rejects frame entry.
 * Do not retain the callback or destroy this owner from inside its callback. */
class BPYTaskMainFrame {
  blender::mixar::parallel::AccessBarrier draining_;
  bool running_ = false;
  bool closed_ = false;

public:
  BPYTaskMainFrame();
  ~BPYTaskMainFrame();
  BPYTaskMainFrame(const BPYTaskMainFrame &) = delete;
  BPYTaskMainFrame &operator=(const BPYTaskMainFrame &) = delete;
  /** True only when the callback ran. Python/C++ exceptions do not retain
   * frame ownership. A pending barrier is retained across unsuccessful polls.
   */
  bool poll(const std::function<void()> &action);
  /** False inside a running frame; never release another frame's ownership. */
  bool close();
  bool pending() const { return bool(draining_); } // Main-only metadata.
};

/** Metadata only. Includes a pending drain, not just an executing callback. */
bool BPY_task_main_frame_busy();
