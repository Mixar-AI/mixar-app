/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "../BPY_task_window_loop.hh"
#include "bpy_task_lifecycle.hh"

/** Owned native input for a deferred Main boundary start. Store values only:
 * no borrowed scene/UI pointers or Python references. start resolves its
 * inputs on attached Main and must submit one started lifecycle. Its destructor
 * must not access Blender or Python. This is not public GUI/source admission.
 */
class BPYTaskWindowRequest {
public:
  virtual ~BPYTaskWindowRequest() = default;
  /** Native-only readiness. False retains the request while ordinary Main
   * frames continue draining pre-existing native jobs. No workers are live. */
  virtual bool ready() { return true; }
  virtual bool start(bContext *C) = 0;
};
/** Queue from Main (including an ordinary operator). First request wins;
 * failure keeps caller ownership. No workers or user callback start here.
 * The next outer loop boundary checks the captured scene epoch before start.
 * Shutdown discards unstarted requests without executing them. */
bool BPY_task_window_loop_schedule(
    std::unique_ptr<BPYTaskWindowRequest> &request);

/** Main-only cooperative cancellation; pending requests are discarded without
 * starting them. A running owner remains retained until completion. */
bool BPY_task_window_loop_cancel();

/** Internal Main submission, not GUI/source admission. Submit a started owner
 * outside frames. On failure ownership stays with the caller. Completion is
 * called once with borrowed result/error under the retained host; release its
 * captured Python references before close. False/exception suppresses exit
 * replay and leaves the edited scene available. No persistence retry occurs.
 * Native-only keepalive owns borrowed policy/checkpoint data until cleanup.
 * Do not store Python references in keepalive; completion captures may own
 * them because those captures are destroyed while the host is still retained.
 */
using BPYTaskWindowCompletion = std::function<bool(PyObject *, PyObject *)>;
bool BPY_task_window_loop_submit(std::unique_ptr<BPYTaskLifecycle> &owner,
                                 const BPYTaskWindowCompletion &completion,
                                 const std::shared_ptr<void> &keepalive = {});
