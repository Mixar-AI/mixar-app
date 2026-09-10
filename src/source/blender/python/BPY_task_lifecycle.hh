/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <memory>

struct bContext;
/** Native continuation with no captured/borrowed state. Resolve any window,
 * scene or operator inputs from the current context when replayed. */
using BPYTaskContinuation = void (*)(bContext *);

/** Main-only native exit interception, before any teardown or context access.
 * Returns true when an active script lifecycle retained the exit code. No
 * Python attachment, scene pointer, or callback escapes this metadata call.
 * The owner must drain, persist, close, then replay the exit on Main. */
bool BPY_task_defer_exit(int exit_code);
/** Capture a whole native lifecycle action before its dialogs or teardown.
 * First pending action wins across exit codes and continuations. Returns true
 * whenever an active Main lifecycle handles the request; no Python required.
 * The caller must supply a non-null function with process lifetime. */
bool BPY_task_defer_continuation(BPYTaskContinuation continuation);

/** Owned native values only: no borrowed scene/window/operator/undo pointers,
 * Python references, or scene access from destruction. Resolve/validate inputs
 * in execute after the lifecycle and its reference cleanup have ended. */
class BPYTaskNativeAction {
public:
  virtual ~BPYTaskNativeAction() = default;
  virtual bool execute(bContext *C) = 0;
};
/** Main-only metadata. No Python attachment or context access is required. */
bool BPY_task_lifecycle_active();
bool BPY_task_transition_capture_allowed();
bool BPY_task_transition_blocked();
/** Returns true when an active owner handles the request. Only a first request
 * transfers ownership; otherwise the caller retains its unused action. */
bool BPY_task_defer_action(std::unique_ptr<BPYTaskNativeAction> &action);
