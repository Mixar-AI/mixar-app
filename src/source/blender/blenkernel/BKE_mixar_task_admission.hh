/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_mixar_batch_admission.hh"

/** Shared by Python host/batch admission and participating native job owners.
 * This metadata coordinates admission, not arbitrary native scene access. */
blender::mixar::parallel::BatchAdmission &BKE_mixar_task_admission();

/** Nonblocking reservation for native work that starts immediately.
 * Check acquisition before reading scene data. May be retained by a job owner
 * until its thread, borrowed data and cleanup are all finished. */
class BKE_MixarTaskJobScope {
  bool acquired_;

public:
  BKE_MixarTaskJobScope();
  ~BKE_MixarTaskJobScope();
  BKE_MixarTaskJobScope(const BKE_MixarTaskJobScope &) = delete;
  BKE_MixarTaskJobScope &operator=(const BKE_MixarTaskJobScope &) = delete;
  explicit operator bool() const { return acquired_; }
};

/** Synchronous Main transition admission. No pins; caller stops/join native
 * actors before scene replacement. Blocks script/foreign legacy admission and
 * new native job starts through callbacks and transition cleanup. */
class BKE_MixarTaskTransitionScope {
  bool acquired_;

public:
  BKE_MixarTaskTransitionScope();
  ~BKE_MixarTaskTransitionScope();
  BKE_MixarTaskTransitionScope(const BKE_MixarTaskTransitionScope &) = delete;
  BKE_MixarTaskTransitionScope &
  operator=(const BKE_MixarTaskTransitionScope &) = delete;
  explicit operator bool() const { return acquired_; }
};
