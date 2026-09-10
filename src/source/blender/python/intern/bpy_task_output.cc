/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_output.hh"

#include <new>
#include <utility>

BPYTaskOutput::Append BPYTaskOutput::append(const char *text, size_t size) {
  std::lock_guard lock(mutex_);
  if (closed_) {
    return Append::Closed;
  }
  if (size > limit_ - text_.size()) {
    return Append::Full;
  }
  text_.append(text, size);
  return Append::Written;
}
void BPYTaskOutput::close() {
  std::lock_guard lock(mutex_);
  closed_ = true;
}
std::string BPYTaskOutput::text() {
  std::lock_guard lock(mutex_);
  return text_;
}

namespace {
constexpr const char *capsule_name = "Mixar.TaskOutput";
using Owner = std::shared_ptr<BPYTaskOutput>;
void free_owner(PyObject *capsule) {
  delete static_cast<Owner *>(PyCapsule_GetPointer(capsule, capsule_name));
}

PyObject *task_print(PyObject *self, PyObject *args, PyObject *kwargs) {
  auto *owner = static_cast<Owner *>(PyCapsule_GetPointer(self, capsule_name));
  if (!owner) {
    return nullptr;
  }
  PyObject *options = kwargs ? PyDict_Copy(kwargs) : PyDict_New();
  if (!options) {
    return nullptr;
  }
  PyObject *sep = PyDict_GetItemString(options, "sep");
  PyObject *end = PyDict_GetItemString(options, "end");
  PyObject *file = PyDict_GetItemString(options, "file");
  PyObject *flush = PyDict_GetItemString(options, "flush");
  if ((sep && sep != Py_None && !PyUnicode_Check(sep)) ||
      (end && end != Py_None && !PyUnicode_Check(end)) ||
      (file && file != Py_None) || (flush && !PyBool_Check(flush))) {
    Py_DECREF(options);
    PyErr_SetString(PyExc_TypeError, "Task print requires text separators, "
                                     "boolean flush and no file target");
    return nullptr;
  }
  if (PyDict_Size(options) !=
      int(bool(sep)) + int(bool(end)) + int(bool(file)) + int(bool(flush))) {
    Py_DECREF(options);
    PyErr_SetString(PyExc_TypeError, "Unknown task print keyword");
    return nullptr;
  }
  sep = sep && sep != Py_None ? Py_NewRef(sep) : PyUnicode_FromString(" ");
  end = end && end != Py_None ? Py_NewRef(end) : PyUnicode_FromString("\n");
  Py_DECREF(options);
  PyObject *parts = sep && end ? PyTuple_New(PyTuple_GET_SIZE(args)) : nullptr;
  for (Py_ssize_t i = 0; parts && i < PyTuple_GET_SIZE(args); ++i) {
    PyObject *text = PyObject_Str(PyTuple_GET_ITEM(args, i));
    if (!text) {
      Py_CLEAR(parts);
      break;
    }
    PyTuple_SET_ITEM(parts, i, text);
  }
  PyObject *joined = parts && sep && end ? PyUnicode_Join(sep, parts) : nullptr;
  PyObject *message = joined ? PyUnicode_Concat(joined, end) : nullptr;
  Py_XDECREF(parts);
  Py_XDECREF(sep);
  Py_XDECREF(end);
  Py_XDECREF(joined);
  if (!message) {
    return nullptr;
  }
  Py_ssize_t size;
  const char *text = PyUnicode_AsUTF8AndSize(message, &size);
  bool success = false;
  if (text) {
    try {
      const auto result = (*owner)->append(text, size_t(size));
      success = result == BPYTaskOutput::Append::Written;
      if (!success) {
        PyErr_SetString(
            result == BPYTaskOutput::Append::Full ? PyExc_BufferError
                                                  : PyExc_RuntimeError,
            result == BPYTaskOutput::Append::Full ? "Task output limit exceeded"
                                                  : "Task output is closed");
      }
    } catch (const std::bad_alloc &) {
      PyErr_NoMemory();
    }
  }
  Py_DECREF(message);
  if (!success) {
    return nullptr;
  }
  Py_RETURN_NONE;
}
PyMethodDef print_method = {"print", _PyCFunction_CAST(task_print),
                            METH_VARARGS | METH_KEYWORDS, nullptr};
} // namespace

PyObject *BPY_task_print_new(std::shared_ptr<BPYTaskOutput> output) {
  Owner *owner;
  try {
    owner = new Owner(std::move(output));
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
  PyObject *capsule = PyCapsule_New(owner, capsule_name, free_owner);
  if (!capsule) {
    delete owner;
    return nullptr;
  }
  PyObject *callable = PyCFunction_New(&print_method, capsule);
  Py_DECREF(capsule);
  return callable;
}
