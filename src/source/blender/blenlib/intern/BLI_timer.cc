/* SPDX-FileCopyrightText: 2018 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 *
 * Mixar overlay of upstream `BLI_timer.cc`: the only change is #timer_mutex.
 * Python worker threads call `bpy.app.timers.register()` while the main thread
 * walks and frees the list without the GIL, so the GIL does not protect it.
 *
 * The mutex covers the list and its nodes only. Never call a timer function or
 * its `user_data_free` with it held: both take the GIL, which a thread waiting
 * for the mutex may own, and both may register or unregister timers. Only the
 * main thread executes timers and frees nodes, so the node it is running stays
 * valid while the mutex is released.
 */

#include "BLI_timer.hh"
#include "BLI_listbase.hh"
#include "BLI_mutex.hh"
#include "BLI_time.hh"

#include "MEM_guardedalloc.h"

namespace blender {

#define GET_TIME() BLI_time_now_seconds()

struct TimedFunction {
  TimedFunction *next, *prev;
  BLI_timer_func func;
  BLI_timer_data_free user_data_free;
  void *user_data;
  double next_time;
  uintptr_t uuid;
  bool tag_removal;
  bool persistent;
};

struct TimerContainer {
  ListBaseT<TimedFunction> funcs;
};

static TimerContainer GlobalTimer = {{nullptr}};

static Mutex timer_mutex;
/* The timer whose function is being called. Unregistering it leaves its user data to
 * #remove_tagged_functions, because the call may still be using it. */
static TimedFunction *running_timer = nullptr;

void BLI_timer_register(uintptr_t uuid,
                        BLI_timer_func func,
                        void *user_data,
                        BLI_timer_data_free user_data_free,
                        double first_interval,
                        bool persistent)
{
  TimedFunction *timed_func = MEM_new_zeroed<TimedFunction>(__func__);
  timed_func->func = func;
  timed_func->user_data_free = user_data_free;
  timed_func->user_data = user_data;
  timed_func->next_time = GET_TIME() + first_interval;
  timed_func->tag_removal = false;
  timed_func->persistent = persistent;
  timed_func->uuid = uuid;

  std::lock_guard lock(timer_mutex);
  BLI_addtail(&GlobalTimer.funcs, timed_func);
}

static void clear_user_data(TimedFunction *timed_func)
{
  if (timed_func->user_data_free) {
    timed_func->user_data_free(timed_func->uuid, timed_func->user_data);
    timed_func->user_data_free = nullptr;
  }
}

bool BLI_timer_unregister(uintptr_t uuid)
{
  TimedFunction removed = {};
  {
    std::lock_guard lock(timer_mutex);
    for (TimedFunction &timed_func : GlobalTimer.funcs) {
      if (timed_func.uuid == uuid && !timed_func.tag_removal) {
        timed_func.tag_removal = true;
        if (&timed_func != running_timer) {
          /* Take the user data over: the node may be freed once the mutex is released. */
          removed = timed_func;
          timed_func.user_data_free = nullptr;
        }
        removed.tag_removal = true;
        break;
      }
    }
  }
  clear_user_data(&removed);
  return removed.tag_removal;
}

bool BLI_timer_is_registered(uintptr_t uuid)
{
  std::lock_guard lock(timer_mutex);
  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    if (timed_func.uuid == uuid && !timed_func.tag_removal) {
      return true;
    }
  }
  return false;
}

static void execute_functions_if_necessary()
{
  double current_time = GET_TIME();

  std::unique_lock lock(timer_mutex);
  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    if (timed_func.tag_removal) {
      continue;
    }
    if (timed_func.next_time > current_time) {
      continue;
    }

    TimedFunction *outer_timer = running_timer;
    running_timer = &timed_func;
    lock.unlock();
    double ret = timed_func.func(timed_func.uuid, timed_func.user_data);
    lock.lock();
    running_timer = outer_timer;

    if (ret < 0) {
      timed_func.tag_removal = true;
    }
    else {
      timed_func.next_time = current_time + ret;
    }
  }
}

static void remove_tagged_functions()
{
  ListBaseT<TimedFunction> removed = {nullptr};
  {
    std::lock_guard lock(timer_mutex);
    for (TimedFunction *timed_func = GlobalTimer.funcs.first(); timed_func;) {
      TimedFunction *next = timed_func->next;
      if (timed_func->tag_removal) {
        BLI_remlink(&GlobalTimer.funcs, timed_func);
        BLI_addtail(&removed, timed_func);
      }
      timed_func = next;
    }
  }
  while (TimedFunction *timed_func = removed.first()) {
    clear_user_data(timed_func);
    BLI_freelinkN(&removed, timed_func);
  }
}

void BLI_timer_execute()
{
  execute_functions_if_necessary();
  remove_tagged_functions();
}

void BLI_timer_free()
{
  {
    std::lock_guard lock(timer_mutex);
    for (TimedFunction &timed_func : GlobalTimer.funcs) {
      timed_func.tag_removal = true;
    }
  }

  remove_tagged_functions();
}

static void remove_non_persistent_functions()
{
  std::lock_guard lock(timer_mutex);
  for (TimedFunction &timed_func : GlobalTimer.funcs) {
    if (!timed_func.persistent) {
      timed_func.tag_removal = true;
    }
  }
}

void BLI_timer_on_file_load()
{
  remove_non_persistent_functions();
}

}  // namespace blender
