/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_main_frame.hh"
#include "bpy_task_script.hh"
#include <optional>

/** Native Main scheduler for one session under a caller-owned source host.
 * Keep that host and borrowed native policy data alive through destruction.
 * All methods require attached Main without pins. request_cancel may be called
 * from the frame callback; it queues intent and never destroys scene state.
 * tick is nonreentrant and must be called outside running frames. It polls at
 * most one Main request and/or one bounded frame, with no native-drain wait.
 *
 * Natural completion finalizes at a boundary without a frame barrier. Persist
 * result() under the outer host, then destroy this scheduler and release the
 * host before executing a scene-replacement/quit continuation. WM integration
 * uses the native window-loop bridge. Never destroy the scheduler from its frame callback. */
class BPYTaskScriptScheduler {
public:
  enum class Tick { Waiting, Frame, Control, Finished, Error };
  struct Snapshot {
    uint64_t ticks, frames, finalizations;
    bool pending_frame, cancel_requested, finished;
  };

private:
  std::unique_ptr<BPYTaskScriptSession> session_;
  std::optional<BPYTaskMainFrame> frame_;
  PyObject *result_ = nullptr, *error_ = nullptr;
  bool ticking_ = false, cancel_requested_ = false;
  uint64_t ticks_ = 0, frames_ = 0, finalizations_ = 0;
  explicit BPYTaskScriptScheduler(
      std::unique_ptr<BPYTaskScriptSession> session);
  Tick finalize();

public:
  ~BPYTaskScriptScheduler();
  BPYTaskScriptScheduler(const BPYTaskScriptScheduler &) = delete;
  BPYTaskScriptScheduler &operator=(const BPYTaskScriptScheduler &) = delete;
  static std::unique_ptr<BPYTaskScriptScheduler>
  start(const std::vector<BPYTaskScript> &scripts,
        const BPYTaskScriptPolicy &policy);
  bool request_cancel();
  Tick tick(const std::function<void()> &frame_action);
  PyObject *result(); // New reference to the cached outcome; rejects early use.
  Snapshot snapshot() const; // Main-only metadata; no native scene access.
};
