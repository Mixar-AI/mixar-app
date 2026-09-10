/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "../BPY_task_lifecycle.hh"
#include "bpy_task_admission.hh"
#include "bpy_task_scheduler.hh"

/** Native Main owner from binding preparation through outcome persistence.
 * Not a Python handle or a GUI admission API. All methods except the metadata
 * exit hook require attached Main without pins. The caller retains borrowed
 * policy/checkpoint data through destruction; no bContext/window is retained.
 *
 * open -> prepare bindings -> start -> tick until Finished -> result/persist
 * -> close -> take_exit -> execute the continuation. close rejects live work;
 * only the emergency destructor blocks. Never destroy this inside a callback.
 * A pending exit suppresses subsequent frame callbacks and drives cancellation
 * one scheduler tick at a time. The first exit code wins until consumed. */
class BPYTaskLifecycle {
public:
  using Tick = BPYTaskScriptScheduler::Tick;
  struct Snapshot {
    bool started, finished, closed, exit_pending, busy, pending_frame,
        continuation_pending, action_pending;
  };

private:
  std::unique_ptr<BPYTaskHostScope> host_;
  std::unique_ptr<BPYTaskScriptScheduler> scheduler_;
  std::optional<int> exit_code_;
  BPYTaskContinuation continuation_ = nullptr;
  std::unique_ptr<BPYTaskNativeAction> action_;
  bool busy_ = false, closed_ = false;
  BPYTaskLifecycle();
  bool entry(bool allow_pending_frame = false);
  friend bool BPY_task_defer_exit(int exit_code);
  friend bool BPY_task_defer_continuation(BPYTaskContinuation continuation);
  friend bool
  BPY_task_defer_action(std::unique_ptr<BPYTaskNativeAction> &action);

public:
  ~BPYTaskLifecycle();
  BPYTaskLifecycle(const BPYTaskLifecycle &) = delete;
  BPYTaskLifecycle &operator=(const BPYTaskLifecycle &) = delete;
  static std::unique_ptr<BPYTaskLifecycle> open();
  bool start(const std::vector<BPYTaskScript> &scripts,
             const BPYTaskScriptPolicy &policy);
  Tick tick(const std::function<void()> &frame_action);
  bool request_cancel(); // Intent only; permitted inside a frame callback.
  PyObject *result(); // New cached reference; host stays owned for persistence.
  /** Invoke completion under the owner's reentrancy guard. Both arguments are
   * borrowed; one of result/error can be null. The host remains retained. */
  bool visit_result(const std::function<bool(PyObject *, PyObject *)> &action);
  bool close(); // Only outside frames, after workers are finalized. Idempotent.
  std::optional<int> take_exit(); // Only after close, consumed at most once.
  BPYTaskContinuation
  take_continuation(); // Same close/one-consumption contract.
  std::unique_ptr<BPYTaskNativeAction> take_action();
  Snapshot snapshot() const; // Main-only metadata.
};
