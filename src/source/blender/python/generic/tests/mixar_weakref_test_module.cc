/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Test-only extension: exercises the real registry without claiming RNA safety.
 */
#include "py_capi_weakref.hh"

static PyC_WeakRefRegistry registry([](PyObject *obj) {
  if (PyObject_SetAttrString(obj, "invalidated", Py_True) < 0) {
    PyErr_WriteUnraisable(obj);
  }
});

static PyObject *add(PyObject *, PyObject *args) {
  PyObject *owner, *obj;
  if (!PyArg_ParseTuple(args, "OO", &owner, &obj)) {
    return nullptr;
  }
  void *key = PyLong_AsVoidPtr(owner);
  if (PyErr_Occurred() || !registry.add(key, obj)) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

static PyObject *release(PyObject *, PyObject *owner) {
  void *key = PyLong_AsVoidPtr(owner);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  registry.release(key);
  Py_RETURN_NONE;
}

static PyObject *visit(PyObject *, PyObject *args) {
  PyObject *owner, *callback;
  if (!PyArg_ParseTuple(args, "OO", &owner, &callback)) {
    return nullptr;
  }
  void *key = PyLong_AsVoidPtr(owner);
  if (PyErr_Occurred() || !registry.visit(key, [](PyObject *obj, void *data) {
        PyObject *result = PyObject_CallOneArg(static_cast<PyObject *>(data), obj);
        if (!result) { return false; }
        Py_DECREF(result);
        return true;
      }, callback)) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

static PyObject *close_registry(PyObject *, PyObject *) {
  registry.close();
  Py_RETURN_NONE;
}

static PyObject *open_registry(PyObject *, PyObject *) {
  registry.open();
  Py_RETURN_NONE;
}

static PyObject *count(PyObject *, PyObject *) {
  return PyLong_FromSize_t(registry.owner_count());
}

static PyMethodDef methods[] = {
    {"add", add, METH_VARARGS, nullptr},
    {"release", release, METH_O, nullptr},
    {"visit", visit, METH_VARARGS, nullptr},
    {"close", close_registry, METH_NOARGS, nullptr},
    {"open", open_registry, METH_NOARGS, nullptr},
    {"count", count, METH_NOARGS, nullptr},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef definition = {PyModuleDef_HEAD_INIT,
                                 "mixar_weakref_test",
                                 nullptr,
                                 -1,
                                 methods,
                                 nullptr,
                                 nullptr,
                                 nullptr,
                                 nullptr};

PyMODINIT_FUNC PyInit_mixar_weakref_test() {
  PyObject *module = PyModule_Create(&definition);
#ifdef Py_GIL_DISABLED
  if (module && PyUnstable_Module_SetGIL(module, Py_MOD_GIL_NOT_USED) < 0) {
    Py_DECREF(module);
    return nullptr;
  }
#endif
  return module;
}
