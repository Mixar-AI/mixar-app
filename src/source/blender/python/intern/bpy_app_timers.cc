/* SPDX-FileCopyrightText: 2023 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#include "BLI_timer.hh"
#include "BLI_threads.hh"

#include <Python.h>

#include <algorithm>
#include <atomic>

#include "BLI_threads.hh"
#include "bpy_app_timers.hh"
#include "bpy_mixar_stall.hh"

#include "WM_stall_monitor.hh"

#include "../generic/py_capi_utils.hh"
#include "../generic/python_compat.hh" /* IWYU pragma: keep. */

namespace blender {

static double handle_returned_value(PyObject *function, PyObject *ret)
{
  if (ret == Py_None) {
    return -1;
  }

  double value = PyFloat_AsDouble(ret);
  if (value == -1.0f && PyErr_Occurred()) {
    PyErr_Clear();
    printf("Error: 'bpy.app.timers' callback ");
    PyObject_Print(function, stdout, Py_PRINT_RAW);
    printf(" did not return None or float.\n");
    return -1;
  }

  value = std::max(value, 0.0);

  return value;
}

static double py_timer_execute(uintptr_t /*uuid*/, void *user_data)
{
  PyGILState_STATE gilstate = PyGILState_Ensure();

  PyObject *function = static_cast<PyObject *>(user_data);

  /* Mixar: stall-monitor breadcrumb naming the timer function. */
  char stall_name[96];
  bpy_mixar_stall_callable_name(function, stall_name, sizeof(stall_name));
  const int stall_index = Mixar_stall_scope_push("timer", stall_name);

  double ret;
  if (PyObject *py_ret = PyObject_CallObject(function, nullptr)) {
    ret = handle_returned_value(function, py_ret);
    Py_DECREF(py_ret);
  }
  else {
    PyErr_PrintEx(0);
    ret = -1;
  }
  Mixar_stall_scope_pop(stall_index);

  PyGILState_Release(gilstate);

  return ret;
}

static void py_timer_free(uintptr_t /*uuid*/, void *user_data)
{
  PyGILState_STATE gilstate = PyGILState_Ensure();

  PyObject *function = static_cast<PyObject *>(user_data);
  Py_DECREF(function);

  PyGILState_Release(gilstate);
}

/* One process-wide socket inbox. Producers receive only a signal callable.
 * No worker accesses Python RNA, the timer list, Main, or a callback pointer.
 * BLI_timer_execute polls this bit without taking the GIL while idle. */
static std::atomic<bool> inbox_pending{false};
static uintptr_t inbox_id = 0;

static PyObject *inbox_signal(PyObject * /*self*/, PyObject * /*args*/)
{
  inbox_pending.store(true, std::memory_order_release);
  Py_RETURN_NONE;
}

static double inbox_poll(uintptr_t uuid, void *data)
{
  if (inbox_pending.load(std::memory_order_acquire) && inbox_pending.exchange(false)) {
    py_timer_execute(uuid, data);
  }
  return 0.0;
}

static PyObject *inbox_install(PyObject * /*self*/, PyObject *callback)
{
  if (!BLI_thread_is_main() || !PyCallable_Check(callback)) {
    return PyErr_Format(PyExc_RuntimeError, "Install the Mixar inbox on the main thread");
  }
  static PyMethodDef signal = {"signal", inbox_signal, METH_NOARGS, nullptr};
  PyObject *notify = PyCFunction_New(&signal, nullptr);
  if (!notify) {
    return nullptr;
  }
  if (inbox_id) {
    BLI_timer_unregister(inbox_id);
  }
  inbox_id = uintptr_t(&inbox_pending);
  Py_INCREF(callback);
  BLI_timer_register(inbox_id, inbox_poll, callback, py_timer_free, 0.0, true);
  return notify;
}

static PyObject *inbox_remove(PyObject * /*self*/, PyObject * /*args*/)
{
  if (!BLI_thread_is_main()) {
    return PyErr_Format(PyExc_RuntimeError, "Remove the Mixar inbox on the main thread");
  }
  if (inbox_id) {
    BLI_timer_unregister(inbox_id);
    inbox_id = 0;
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_app_timers_register_doc,
    ".. function:: register(function, *, first_interval=0, persistent=False)\n"
    "\n"
    "   Add a new function that will be called after the specified amount of seconds.\n"
    "   The function gets no arguments and is expected to return either None or a float.\n"
    "   If ``None`` is returned, the timer will be unregistered.\n"
    "   A returned number specifies the delay until the function is called again.\n"
    "   ``functools.partial`` can be used to assign some parameters.\n"
    "\n"
    "   :param function: The function that should called.\n"
    "   :type function: Callable[[], float | None]\n"
    "   :param first_interval: Seconds until the callback should be called the first time.\n"
    "   :type first_interval: float\n"
    "   :param persistent: Don't remove timer when a new file is loaded.\n"
    "   :type persistent: bool\n");
static PyObject *bpy_app_timers_register(PyObject * /*self*/, PyObject *args, PyObject *kw)
{
  PyObject *function;
  double first_interval = 0;
  int persistent = false;

  static const char *_keywords[] = {"function", "first_interval", "persistent", nullptr};
  static _PyArg_Parser _parser = {
      "O"  /* `function` */
      "|$" /* Optional, keyword only arguments. */
      "d"  /* `first_interval` */
      "p"  /* `persistent` */
      ":register",
      _keywords,
      nullptr,
  };
  if (!_PyArg_ParseTupleAndKeywordsFast(
          args, kw, &_parser, &function, &first_interval, &persistent))
  {
    return nullptr;
  }

  if (!PyCallable_Check(function)) {
    PyErr_SetString(PyExc_TypeError, "function is not callable");
    return nullptr;
  }

  Py_INCREF(function);
  BLI_timer_register(
      intptr_t(function), py_timer_execute, function, py_timer_free, first_interval, persistent);
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_app_timers_unregister_doc,
    ".. function:: unregister(function)\n"
    "\n"
    "   Unregister timer.\n"
    "\n"
    "   :param function: Function to unregister.\n"
    "   :type function: Callable[[], float | None]\n");
static PyObject *bpy_app_timers_unregister(PyObject * /*self*/, PyObject *function)
{
  if (!BLI_timer_unregister(intptr_t(function))) {
    PyErr_SetString(PyExc_ValueError, "function is not registered");
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_app_timers_is_registered_doc,
    ".. function:: is_registered(function)\n"
    "\n"
    "   Check if this function is registered as a timer.\n"
    "\n"
    "   :param function: Function to check.\n"
    "   :type function: Callable[[], float | None]\n"
    "   :return: True when this function is registered, otherwise False.\n"
    "   :rtype: bool\n");
static PyObject *bpy_app_timers_is_registered(PyObject * /*self*/, PyObject *function)
{
  const bool ret = BLI_timer_is_registered(intptr_t(function));
  return PyBool_FromLong(ret);
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

PyObject *bpy_mixar_inspection(PyObject *self, PyObject *args);
PyObject *bpy_mixar_snapshot(PyObject *self, PyObject *args);

#ifdef __linux__
static PyObject *worker_limit(PyObject *, PyObject *)
{
  return PyLong_FromLong(BLI_system_thread_count());
}
#endif

static PyMethodDef M_AppTimers_methods[] = {
    {"_mixar_inspection", bpy_mixar_inspection, METH_VARARGS, nullptr},
#ifdef __linux__
    {"_mixar_worker_limit", worker_limit, METH_NOARGS, nullptr},
#endif
    {"_mixar_snapshot", bpy_mixar_snapshot, METH_VARARGS, "Original-ID snapshots for GUI callbacks."},
    {"_mixar_inbox_install", inbox_install, METH_O, nullptr},
    {"_mixar_inbox_remove", inbox_remove, METH_NOARGS, nullptr},
    {"register",
     reinterpret_cast<PyCFunction>(bpy_app_timers_register),
     METH_VARARGS | METH_KEYWORDS,
     bpy_app_timers_register_doc},
    {"unregister",
     static_cast<PyCFunction>(bpy_app_timers_unregister),
     METH_O,
     bpy_app_timers_unregister_doc},
    {"is_registered",
     static_cast<PyCFunction>(bpy_app_timers_is_registered),
     METH_O,
     bpy_app_timers_is_registered_doc},
    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static PyModuleDef M_AppTimers_module_def = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "bpy.app.timers",
    /*m_doc*/ nullptr,
    /*m_size*/ 0,
    /*m_methods*/ M_AppTimers_methods,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ nullptr,
};

PyObject *BPY_app_timers_module()
{
  PyObject *sys_modules = PyImport_GetModuleDict();
  PyObject *mod = PyModule_Create(&M_AppTimers_module_def);
  PyC_Module_AddToSysModules(sys_modules, mod);
  return mod;
}

}  // namespace blender
