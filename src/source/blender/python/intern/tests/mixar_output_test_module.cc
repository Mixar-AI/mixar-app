/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
/* Standalone test host for the actual task output implementation, not bpy. */
#include "../bpy_task_output.hh"
#include <new>

namespace {
using Owner = std::shared_ptr<BPYTaskOutput>;
constexpr const char *name = "Mixar.OutputTestOwner";
void destroy(PyObject *capsule) {
  delete static_cast<Owner *>(PyCapsule_GetPointer(capsule, name));
}
PyObject *make(PyObject *, PyObject *limit) {
  const size_t size = PyLong_AsSize_t(limit);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  Owner *owner;
  try {
    owner = new Owner(std::make_shared<BPYTaskOutput>(size));
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
  PyObject *capsule = PyCapsule_New(owner, name, destroy);
  if (!capsule) {
    delete owner;
    return nullptr;
  }
  PyObject *printer = BPY_task_print_new(*owner);
  PyObject *result = printer ? PyTuple_Pack(2, printer, capsule) : nullptr;
  Py_XDECREF(printer);
  Py_DECREF(capsule);
  return result;
}
PyObject *read(PyObject *, PyObject *capsule) {
  auto *owner = static_cast<Owner *>(PyCapsule_GetPointer(capsule, name));
  if (!owner) {
    return nullptr;
  }
  try {
    const std::string value = (*owner)->text();
    return PyUnicode_DecodeUTF8(value.data(), value.size(), "strict");
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}
PyObject *close(PyObject *, PyObject *capsule) {
  auto *owner = static_cast<Owner *>(PyCapsule_GetPointer(capsule, name));
  if (!owner) {
    return nullptr;
  }
  (*owner)->close();
  Py_RETURN_NONE;
}
PyMethodDef methods[] = {{"make", make, METH_O, nullptr},
                         {"read", read, METH_O, nullptr},
                         {"close", close, METH_O, nullptr},
                         {nullptr, nullptr, 0, nullptr}};
int initialize(PyObject *) { return 0; }
PyModuleDef_Slot slots[] = {
    {Py_mod_exec, reinterpret_cast<void *>(initialize)},
    {Py_mod_multiple_interpreters, Py_MOD_MULTIPLE_INTERPRETERS_NOT_SUPPORTED},
    {Py_mod_gil, Py_MOD_GIL_NOT_USED}, {0, nullptr}};
PyModuleDef module = {PyModuleDef_HEAD_INIT, "mixar_output_test", nullptr, 0,
                      methods, slots, nullptr, nullptr, nullptr};
}  // namespace
PyMODINIT_FUNC PyInit_mixar_output_test() { return PyModuleDef_Init(&module); }
