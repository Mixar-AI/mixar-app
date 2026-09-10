/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_main_frame.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_task_admission.hh"
#include <utility>

namespace {
// Main-only, including the interval between nonblocking drain polls.
BPYTaskMainFrame *owner = nullptr;
} // namespace

bool BPY_task_main_frame_busy() {
  return BLI_thread_is_main() && owner != nullptr;
}

BPYTaskMainFrame::BPYTaskMainFrame() { BLI_assert(BLI_thread_is_main()); }
BPYTaskMainFrame::~BPYTaskMainFrame() {
  BLI_assert(BLI_thread_is_main() && !running_);
  close();
}

bool BPYTaskMainFrame::close() {
  BLI_assert(BLI_thread_is_main());
  if (running_) {
    return false;
  }
  draining_ = {};
  if (owner == this) {
    owner = nullptr;
  }
  closed_ = true;
  return true;
}

bool BPYTaskMainFrame::poll(const std::function<void()> &action) {
  BLI_assert(BLI_thread_is_main());
  BLI_assert(!BKE_mixar_task_lifetime_domain().current_thread_pinned());
  if (closed_ || running_ || (owner && owner != this)) {
    return false;
  }
  if (!draining_) {
    draining_ = BKE_mixar_task_access_registry().request_barrier();
    if (!draining_) {
      return false;
    }
    owner = this;
  }
  if (!draining_.ready()) {
    return false;
  }
  // This local owner hides the running barrier from nested poll/close. Its
  // destructor runs after the RNA grant, including C++ exception unwinding.
  struct Running {
    BPYTaskMainFrame &frame;
    blender::mixar::parallel::AccessBarrier barrier;
    ~Running() {
      barrier = {};
      frame.running_ = false;
      owner = nullptr;
    }
  } running{*this, std::move(draining_)};
  running_ = true;
  BPYTaskMainAccessScope access;
  action();
  return true;
}
