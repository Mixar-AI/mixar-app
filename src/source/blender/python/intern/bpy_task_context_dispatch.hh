/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_main_dispatch.hh"
#include "BLI_mixar_task_changes.hh"

/** Submit an audited Main action with an owned task-context snapshot. Python
 * captures belong in keepalive; ownership, cancellation and no-replay semantics
 * are those of the underlying dispatcher. No worker native context crosses. */
PyObject *
BPY_task_context_dispatch(BPYTaskMainDispatcher &dispatcher, uint64_t epoch,
                          blender::mixar::parallel::NativeHandle owner,
                          std::function<PyObject *()> action,
                          std::initializer_list<PyObject *> keepalive,
                          std::chrono::steady_clock::time_point deadline,
                          const std::atomic<bool> *cancelled = nullptr,
                          unsigned changes = blender::mixar::parallel::NoChange);
