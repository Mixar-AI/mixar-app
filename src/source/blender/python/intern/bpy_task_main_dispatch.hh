/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <Python.h>
#include <atomic>
#include <chrono>
#include <functional>
#include <initializer_list>
#include <memory>

#include "BLI_mixar_native_access.hh"

/** Main owns the dispatcher and pumps while workers run. Python must be
 * attached for construction, invoke, pump, close and destruction. Wait/wake
 * and snapshot use native metadata only. No pins may span invoke or pump.
 * Actions are audited C++ callbacks; every captured Python object must also be
 * in keepalive. Other legacy actors must be excluded by the execution session.
 */
class BPYTaskMainDispatcher {
  struct State;
  std::shared_ptr<State> state_;

public:
  struct Snapshot {
    size_t pending;
    uint64_t executed;
    uint64_t withdrawn;
    bool closed;
  };
  /** Main-only publication hook, run after draining native leases and before
   * each admitted action. False prevents the action and propagates its error.
   * The hook's captures must outlive this dispatcher and all pending requests. */
  explicit BPYTaskMainDispatcher(size_t capacity = 64,
                                 std::function<bool()> before_action = {});
  ~BPYTaskMainDispatcher();
  BPYTaskMainDispatcher(const BPYTaskMainDispatcher &) = delete;
  BPYTaskMainDispatcher &operator=(const BPYTaskMainDispatcher &) = delete;

  PyObject *invoke(uint64_t epoch, blender::mixar::parallel::NativeHandle owner,
                   std::function<PyObject *()> action,
                   std::initializer_list<PyObject *> keepalive,
                   std::chrono::steady_clock::time_point deadline,
                   const std::atomic<bool> *cancelled = nullptr);
  /** Poll one request without waiting for native leases to drain. A pending
   * barrier remains owned across polls; close releases it. This is NOT a grant
   * for an unaudited GUI/evaluator to access scene data between polls. The
   * dispatched action itself is synchronous and must still be bounded. */
  bool poll();
  /** Blocking background adapter; interactive schedulers must use poll(). */
  bool pump();
  void close();
  void wake();
  void wait_for_activity(std::chrono::milliseconds duration);
  Snapshot snapshot() const;
};
