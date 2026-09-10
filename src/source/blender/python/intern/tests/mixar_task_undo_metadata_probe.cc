/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../bpy_capi_utils.hh"
#include "../bpy_task_window_loop.hh"
#include "WM_api.hh"
#include <thread>

struct ValueAction : BPYTaskNativeAction {
  int value;
  explicit ValueAction(int value) : value(value) {}
  bool execute(bContext *) override {
    return value == 47 && !BPY_task_transition_blocked();
  }
};
bool BPY_task_undo_action_metadata_probe() {
  auto owner = BPYTaskLifecycle::open();
  if (!owner) {
    return false;
  }
  std::unique_ptr<BPYTaskNativeAction> action =
      std::make_unique<ValueAction>(47);
  bool rejected = false;
  std::thread foreign([&] { rejected = !BPY_task_defer_action(action); });
  Py_BEGIN_ALLOW_THREADS foreign.join();
  Py_END_ALLOW_THREADS bool valid =
      rejected && action && BPY_task_defer_action(action) && !action;
  valid &= owner->snapshot().action_pending &&
           (owner->take_action() == nullptr &&
            PyErr_ExceptionMatches(PyExc_RuntimeError));
  PyErr_Clear();
  valid &= BPY_task_defer_continuation([](bContext *) {});
  WM_exit_request(nullptr, 91);
  valid &= owner->close();
  action = owner->take_action();
  valid &= action && action->execute(BPY_context_get()) &&
           !owner->take_action() && !owner->take_continuation() &&
           !owner->take_exit();
  if (!valid && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_AssertionError, "Owned undo action metadata failed");
  }
  return valid;
}
