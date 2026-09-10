/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
#include <atomic>
#include <chrono>

/** Cooperative Python execution checks on the current attached worker only.
 * No pins/leases may be held across Python evaluation. Native blocking calls
 * still need their own cancellation protocol. This is not a sandbox or a hard
 * timeout: a script can catch exceptions or replace tracing.
 */
class BPYTaskExecutionScope {
  const std::atomic<bool> *cancelled_;
  std::chrono::steady_clock::time_point deadline_;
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
                        std::chrono::steady_clock::time_point deadline);
  ~BPYTaskExecutionScope();
  bool enter();
  /** Check again after evaluation, including when the script caught a stop.
   * Keeps an existing exception; a caught stop cannot become a successful
   * result.
   */
  bool finish();
  uint64_t events() const { return events_; }
  BPYTaskExecutionScope(const BPYTaskExecutionScope &) = delete;
  BPYTaskExecutionScope &operator=(const BPYTaskExecutionScope &) = delete;
};
