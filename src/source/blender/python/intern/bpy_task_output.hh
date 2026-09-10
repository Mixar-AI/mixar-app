/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <Python.h>
#include <memory>
#include <mutex>
#include <string>

/** Native-only storage; no Python callback or decref under its metadata lock.
 */
class BPYTaskOutput {
  std::mutex mutex_;
  std::string text_;
  size_t limit_;
  bool closed_ = false;

public:
  enum class Append { Written, Full, Closed };
  explicit BPYTaskOutput(size_t limit = 65536) : limit_(limit) {}
  Append append(const char *text, size_t size);
  void close();
  std::string text();
};

/** Owned callable retains the native sink independently of its task's lifetime.
 * Requires attached Python. Explicit file targets are not admitted. */
PyObject *BPY_task_print_new(std::shared_ptr<BPYTaskOutput> output);
