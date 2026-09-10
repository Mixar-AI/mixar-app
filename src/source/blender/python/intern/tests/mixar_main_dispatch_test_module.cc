/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
/* Test-only native host shims. This module validates dispatcher ownership and
 * Python transport; only the separate app probes validate actual Blender data.
 */
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_threads.h"
#include "mixar_task_main_dispatch_probe.hh"
#include <Python.h>
#include <thread>

namespace {
blender::mixar::parallel::LifetimeDomain lifetime;
blender::mixar::parallel::NativeAccessRegistry registry(lifetime);
std::thread::id main_thread;
uint64_t generation = 1;
PyObject *run(PyObject *, PyObject *) {
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Dispatcher probe requires its main thread");
    return nullptr;
  }
  int value = 1;
  const uint64_t identity = generation++;
  auto handle = registry.publish(&value, identity);
  bool passed = BPY_task_main_dispatch_probe(handle, registry.snapshot().epoch);
  registry.retire(&value, identity);
  if (!passed) {
    return nullptr;
  }
  Py_RETURN_TRUE;
}
int initialize(PyObject *) {
  main_thread = std::this_thread::get_id();
  return 0;
}
PyMethodDef methods[] = {{"run", run, METH_NOARGS, nullptr},
                         {nullptr, nullptr, 0, nullptr}};
PyModuleDef_Slot slots[] = {
    {Py_mod_exec, reinterpret_cast<void *>(initialize)},
    {Py_mod_multiple_interpreters, Py_MOD_MULTIPLE_INTERPRETERS_NOT_SUPPORTED},
    {Py_mod_gil, Py_MOD_GIL_NOT_USED},
    {0, nullptr}};
PyModuleDef module = {PyModuleDef_HEAD_INIT,
                      "mixar_dispatch_test",
                      nullptr,
                      0,
                      methods,
                      slots,
                      nullptr,
                      nullptr,
                      nullptr};
} // namespace

int BLI_thread_is_main() { return std::this_thread::get_id() == main_thread; }
blender::mixar::parallel::LifetimeDomain &BKE_mixar_task_lifetime_domain() {
  return lifetime;
}
blender::mixar::parallel::NativeAccessRegistry &
BKE_mixar_task_access_registry() {
  return registry;
}
PyMODINIT_FUNC PyInit_mixar_dispatch_test() {
  return PyModuleDef_Init(&module);
}
