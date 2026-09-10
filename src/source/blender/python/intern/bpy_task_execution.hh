/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
#include <atomic>
#include <chrono>
#include <unordered_set>

/** Cooperative Python execution checks on the current attached worker only.
 * No pins/leases may be held across Python evaluation. Native blocking calls
 * still need their own cancellation protocol. This is not a sandbox or a hard
 * timeout. Public source admission must reject stop-catching control flow and
 * unbounded finally blocks; this scope alone cannot constrain arbitrary Python.
 */
class BPYTaskExecutionScope {
  const std::atomic<bool> *cancelled_;
  std::chrono::steady_clock::time_point deadline_;
  PyObject *code_; /* Borrowed from the prepared task through evaluation/join. */
  std::unordered_set<PyCodeObject *> source_codes_;
  Py_tracefunc previous_trace_ = nullptr;
  PyObject *previous_object_ = nullptr;
  BPYTaskExecutionScope *previous_scope_ = nullptr;
  uint64_t events_ = 0;
  enum class Stop { None, Cancelled, Deadline } stop_ = Stop::None;
  bool entered_ = false;
  static int trace(PyObject *, PyFrameObject *, int, PyObject *);
  int check(bool force);
  void raise_stop();

public:
  BPYTaskExecutionScope(const std::atomic<bool> *cancelled,
                        std::chrono::steady_clock::time_point deadline,
                        PyObject *code);
  ~BPYTaskExecutionScope();
  bool enter();
  /** Check again after evaluation. A latched stop retains cancellation/deadline
   * attribution over cleanup errors; unrelated script errors remain unchanged.
   */
  bool finish();
  /** Submitted source line events; internal callbacks and finalizer events excluded. */
  uint64_t events() const { return events_; }
  BPYTaskExecutionScope(const BPYTaskExecutionScope &) = delete;
  BPYTaskExecutionScope &operator=(const BPYTaskExecutionScope &) = delete;
};
