/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <Python.h>
#include <cstring>
#include <new>
#include <stdexcept>
#include <vector>

/** Snapshot Python input while attached, without holding any native lease.
 * The native operation sees only this owned vector. Exporters and __float__
 * implementations may execute Python, so they must finish before admission.
 * Callers must not concurrently mutate an exported buffer during snapshotting.
 */
class PyC_OwnedFloatBuffer {
  struct Buffer {
    Py_buffer view = {};
    ~Buffer() {
      if (view.obj) {
        PyBuffer_Release(&view);
      }
    }
  };
  struct Tuple {
    PyObject *object;
    ~Tuple() { Py_XDECREF(object); }
  };
  std::vector<float> values_;

public:
  bool from_python(PyObject *input) {
    try {
      if (PyObject_CheckBuffer(input)) {
        Buffer buffer;
        if (PyObject_GetBuffer(input, &buffer.view,
                               PyBUF_CONTIG_RO | PyBUF_FORMAT) < 0) {
          return false;
        }
        const auto &view = buffer.view;
        if (view.ndim == 1 && view.itemsize == sizeof(float) && view.format &&
            std::strcmp(view.format, "f") == 0 && view.len >= 0 &&
            view.len % sizeof(float) == 0) {
          values_.resize(size_t(view.len) / sizeof(float));
          if (!values_.empty()) {
            std::memcpy(values_.data(), view.buf, size_t(view.len));
          }
          return true;
        }
      }
      /* A tuple owns every item throughout potentially reentrant conversion. */
      Tuple tuple{PySequence_Tuple(input)};
      if (!tuple.object) {
        return false;
      }
      const Py_ssize_t count = PyTuple_GET_SIZE(tuple.object);
      values_.resize(size_t(count));
      for (Py_ssize_t i = 0; i < count; ++i) {
        const double value =
            PyFloat_AsDouble(PyTuple_GET_ITEM(tuple.object, i));
        if (PyErr_Occurred()) {
          return false;
        }
        values_[size_t(i)] = float(value);
      }
      return true;
    } catch (const std::bad_alloc &) {
      PyErr_NoMemory();
      return false;
    } catch (const std::length_error &) {
      PyErr_SetString(PyExc_OverflowError, "Native float buffer is too large");
      return false;
    }
  }
  const float *data() const { return values_.data(); }
  size_t size() const { return values_.size(); }
};
