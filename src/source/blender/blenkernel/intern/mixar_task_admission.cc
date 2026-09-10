/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BKE_mixar_task_admission.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"

blender::mixar::parallel::BatchAdmission &BKE_mixar_task_admission() {
  static blender::mixar::parallel::BatchAdmission admission;
  return admission;
}

BKE_MixarTaskJobScope::BKE_MixarTaskJobScope()
    : acquired_(BKE_mixar_task_admission().try_reserve_job()) {}

BKE_MixarTaskJobScope::~BKE_MixarTaskJobScope() {
  if (acquired_) {
    BKE_mixar_task_admission().release_job();
  }
}

BKE_MixarTaskTransitionScope::BKE_MixarTaskTransitionScope()
    : acquired_(BLI_thread_is_main() &&
                !BKE_mixar_task_lifetime_domain().current_thread_pinned() &&
                BKE_mixar_task_admission().try_transition()) {}
BKE_MixarTaskTransitionScope::~BKE_MixarTaskTransitionScope() {
  if (acquired_) {
    BKE_mixar_task_admission().end_transition();
  }
}
