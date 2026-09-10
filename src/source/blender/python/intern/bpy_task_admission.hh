/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** Worker admission lifetime is independent of roots and Python tracing. */
class BPYTaskAdmissionScope {
  BPYTaskAdmissionScope *previous_;

public:
  BPYTaskAdmissionScope();
  ~BPYTaskAdmissionScope();
  BPYTaskAdmissionScope(const BPYTaskAdmissionScope &) = delete;
  BPYTaskAdmissionScope &operator=(const BPYTaskAdmissionScope &) = delete;
};
bool BPY_task_admission_active();
/** Called at unaudited RNA entry points, before native pointer access. */
int BPY_task_rna_legacy_check();

/** Native-only Main grant. Only session lifecycle, barrier-owned dispatch and
 * a drained Main frame may construct it. Never retain it between event ticks.
 * These callers prove quiescence or own a drained native barrier themselves. */
class BPYTaskMainAccessScope {
  friend class BPYTaskScriptSession;
  friend class BPYTaskMainDispatcher;
  friend class BPYTaskMainFrame;
  BPYTaskMainAccessScope();
  ~BPYTaskMainAccessScope();
  BPYTaskMainAccessScope(const BPYTaskMainAccessScope &) = delete;
  BPYTaskMainAccessScope &operator=(const BPYTaskMainAccessScope &) = delete;
};

bool BPY_task_main_access_active(); // Metadata only; does not grant access.
/** Main metadata: an unclassified RNA continuation has not returned yet. */
bool BPY_task_main_legacy_active();

/** Main-only reference cleanup. Reentrant finalizers cannot enter RNA or start
 * a batch while detached native elements await alias invalidation. */
class BPYTaskRNAInvalidationScope {
public:
  BPYTaskRNAInvalidationScope();
  ~BPYTaskRNAInvalidationScope();
  BPYTaskRNAInvalidationScope(const BPYTaskRNAInvalidationScope &) = delete;
  BPYTaskRNAInvalidationScope &operator=(const BPYTaskRNAInvalidationScope &) = delete;
};

/** Covers unrelated RNA calls at guarded native entry intervals. Main must
 * have a classified access grant while a batch is admitted. */
class BPYTaskLegacyScope {
  bool retained_ = false;
  bool retained_main_ = false;

public:
  bool enter();
  ~BPYTaskLegacyScope();
  BPYTaskLegacyScope() = default;
  BPYTaskLegacyScope(const BPYTaskLegacyScope &) = delete;
  BPYTaskLegacyScope &operator=(const BPYTaskLegacyScope &) = delete;
};
/** Main owns one batch through cleanup. Acquisition never blocks on Python. */
class BPYTaskBatchScope {
  bool retained_ = false;

public:
  bool enter();
  ~BPYTaskBatchScope();
  BPYTaskBatchScope() = default;
  BPYTaskBatchScope(const BPYTaskBatchScope &) = delete;
  BPYTaskBatchScope &operator=(const BPYTaskBatchScope &) = delete;
};
/** Main controller ownership through preparation, batches and persistence.
 * A host can contain sequential batches, but neither hosts nor batches nest. */
class BPYTaskHostScope {
  bool retained_ = false;

public:
  bool enter();
  ~BPYTaskHostScope();
  BPYTaskHostScope() = default;
  BPYTaskHostScope(const BPYTaskHostScope &) = delete;
  BPYTaskHostScope &operator=(const BPYTaskHostScope &) = delete;
};
bool BPY_task_host_active();
bool BPY_task_batch_active();
bool BPY_task_unmanaged_blocked();

/** Keep admission alive through the native caller, including Python conversion.
 * Do not wrap this macro in a shorter-lived block. */
#ifdef MIXAR_PARALLEL_PYTHON_ABI
#define BPY_TASK_JOIN_INNER(a, b) a##b
#define BPY_TASK_JOIN(a, b) BPY_TASK_JOIN_INNER(a, b)
#define BPY_TASK_LEGACY_CHECK(result)                                          \
  BPYTaskLegacyScope BPY_TASK_JOIN(legacy_scope_, __LINE__);                   \
  if (!BPY_TASK_JOIN(legacy_scope_, __LINE__).enter() ||                       \
      BPY_task_rna_legacy_check() < 0) {                                       \
    return result;                                                             \
  }                                                                            \
  (void)0
#else
#define BPY_TASK_LEGACY_CHECK(result) (void)0
#endif
