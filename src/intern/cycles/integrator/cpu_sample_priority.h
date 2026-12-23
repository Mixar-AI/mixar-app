/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#ifdef _WIN32
#  include "util/windows.h"
#elif defined(__APPLE__)
#  include <pthread.h>
#  include <pthread/qos.h>
#endif

CCL_NAMESPACE_BEGIN

#ifdef _WIN32
/* Cycles is linked into the executable. Capture the UI thread at CRT startup,
 * before the session or any TBB worker can execute a sample. */
static const DWORD cycles_main_thread_id = GetCurrentThreadId();
#endif

/* Scope the change to a leaf range. The session thread can execute ranges
 * itself. TBB may keep workers in an arena past execute(), or switch arenas
 * at a task boundary, so arena destruction is too late to restore priority. */
class CPUSamplePriority {
 public:
  CPUSamplePriority()
  {
#ifdef _WIN32
    if (GetCurrentThreadId() != cycles_main_thread_id &&
        GetThreadPriority(GetCurrentThread()) == THREAD_PRIORITY_NORMAL)
    {
      changed_ = SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL) != 0;
    }
#elif defined(__APPLE__)
    /* UNSPECIFIED cannot be restored. Stay within the requested class so
     * scheduling on performance cores remains available. */
    if (!pthread_main_np() && pthread_get_qos_class_np(pthread_self(), &qos_, &relative_) == 0 &&
        qos_ != QOS_CLASS_UNSPECIFIED && relative_ == 0)
    {
      changed_ = pthread_set_qos_class_self_np(qos_, -2) == 0;
    }
#endif
  }

  ~CPUSamplePriority()
  {
#ifdef _WIN32
    if (changed_) {
      SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_NORMAL);
    }
#elif defined(__APPLE__)
    if (changed_) {
      pthread_set_qos_class_self_np(qos_, relative_);
    }
#endif
  }

  CPUSamplePriority(const CPUSamplePriority &) = delete;
  CPUSamplePriority &operator=(const CPUSamplePriority &) = delete;

 private:
#if defined(_WIN32) || defined(__APPLE__)
  bool changed_ = false;
#endif
#ifdef __APPLE__
  qos_class_t qos_ = QOS_CLASS_UNSPECIFIED;
  int relative_ = 0;
#endif
};

CCL_NAMESPACE_END
