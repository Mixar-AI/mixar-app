/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_assert.h"
#include "BLI_threads.h"
#include "bpy_task_admission.hh"

namespace {
thread_local unsigned main_access_depth = 0;
} // namespace
BPYTaskMainAccessScope::BPYTaskMainAccessScope() {
  BLI_assert(BLI_thread_is_main());
  BLI_assert(!BKE_mixar_task_lifetime_domain().current_thread_pinned());
  BLI_assert(BKE_mixar_task_access_registry().snapshot().active_tasks == 0);
  ++main_access_depth;
}
BPYTaskMainAccessScope::~BPYTaskMainAccessScope() {
  BLI_assert(BLI_thread_is_main() && main_access_depth > 0);
  --main_access_depth;
}
bool BPY_task_main_access_active() {
  return BLI_thread_is_main() && main_access_depth != 0;
}
