/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <mutex>

#include "BLI_assert.hh"
#include "BLI_threads.hh"
#include "GPU_context.hh"

namespace blender {

/* Normal submissions are still ordered by the outer draw_mutex. For GL the
 * inner context lock must also support nonblocking orphan collection. */
class DrawContextLock {
  TicketMutex *ticket_ = nullptr;
  std::mutex gl_mutex_;
  /* Only touched on the main thread. A nested draw can temporarily release
   * the active context while retaining the context lock. */
  bool main_owns_ = false;

 public:
  void init()
  {
    if (GPU_backend_get_type() != GPU_BACKEND_OPENGL) {
      ticket_ = BLI_ticket_mutex_alloc();
    }
  }

  ~DrawContextLock()
  {
    if (ticket_) {
      BLI_ticket_mutex_free(ticket_);
    }
  }

  void lock()
  {
    if (ticket_) {
      BLI_ticket_mutex_lock(ticket_);
      return;
    }
    gl_mutex_.lock();
    if (BLI_thread_is_main()) {
      main_owns_ = true;
    }
  }

  bool try_lock()
  {
    BLI_assert(BLI_thread_is_main());
    if (ticket_ || main_owns_ || !gl_mutex_.try_lock()) {
      return false;
    }
    main_owns_ = true;
    return true;
  }

  void unlock()
  {
    if (ticket_) {
      BLI_ticket_mutex_unlock(ticket_);
      return;
    }
    if (BLI_thread_is_main()) {
      main_owns_ = false;
    }
    gl_mutex_.unlock();
  }
};

}  // namespace blender
