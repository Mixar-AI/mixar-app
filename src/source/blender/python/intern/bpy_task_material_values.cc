/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_mixar_task_changes.hh"
#include "DNA_material_types.h"
#include "bpy_task_material.hh"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace {
enum class Property { Color, Roughness, Metallic };
bool number(PyObject *value, float &out) {
  if (!PyLong_CheckExact(value) && !PyFloat_CheckExact(value)) {
    PyErr_SetString(PyExc_TypeError, "Material value requires exact numbers");
    return false;
  }
  const double input = PyFloat_AsDouble(value);
  if (PyErr_Occurred()) {
    return false;
  }
  if (!std::isfinite(input) ||
      std::abs(input) > std::numeric_limits<float>::max()) {
    PyErr_SetString(PyExc_ValueError,
                    "Material value is outside finite float range");
    return false;
  }
  out = float(input);
  return true;
}
bool inputs(PyObject *value, Property property, std::array<float, 4> &out) {
  if (property != Property::Color) {
    if (!number(value, out[0])) {
      return false;
    }
    // Match the RNA hard range, including Blender's clamp semantics.
    out[0] = std::clamp(out[0], 0.0f, 1.0f);
    return true;
  }
  if (!PyList_CheckExact(value) && !PyTuple_CheckExact(value)) {
    PyErr_SetString(PyExc_TypeError,
                    "Material color requires an exact list or tuple");
    return false;
  }
  PyObject *copy = PySequence_Tuple(value);
  if (!copy) {
    return false;
  }
  bool ok = PyTuple_GET_SIZE(copy) == 4;
  if (!ok) {
    PyErr_SetString(PyExc_ValueError, "Material color requires four values");
  }
  for (int i = 0; ok && i < 4; ++i) {
    ok = number(PyTuple_GET_ITEM(copy, i), out[i]);
    out[i] = std::max(0.0f, out[i]); // RNA PROP_COLOR hard minimum.
  }
  Py_DECREF(copy);
  return ok;
}
} // namespace
PyObject *BPY_task_material_values(const BPYTaskMaterialRoot &root,
                                   const char *name, PyObject *value,
                                   uint64_t epoch,
                                   BPYTaskConflictWait waiting) {
  using namespace blender::mixar::parallel;
  Property property;
  if (std::strcmp(name, "diffuse_color") == 0) {
    property = Property::Color;
  } else if (std::strcmp(name, "roughness") == 0) {
    property = Property::Roughness;
  } else if (std::strcmp(name, "metallic") == 0) {
    property = Property::Metallic;
  } else {
    PyErr_SetString(PyExc_RuntimeError,
                    "Material property is outside the task contract");
    return nullptr;
  }
  std::array<float, 4> values{};
  if (value && !inputs(value, property, values)) {
    return nullptr;
  }
  NativeAdmissionStatus status = NativeAdmissionStatus::Conflict;
  bool valid = false, failed = false, cancelled = false, timed_out = false,
       pinned = false, journal_admitted = true;
  Py_BEGIN_ALLOW_THREADS try {
    auto &registry = BKE_mixar_task_access_registry();
    while (true) {
      cancelled = waiting.cancelled && waiting.cancelled->load();
      timed_out = waiting.enabled &&
                  std::chrono::steady_clock::now() >= waiting.deadline;
      if (cancelled || timed_out) {
        break;
      }
      const auto token = registry.change_token();
      {
        NativeAccess access(registry, epoch,
                            {{root.handle.resource,
                              value ? AccessMode::Write : AccessMode::Read}});
        status = access.status();
        if (access) {
          auto *id = const_cast<ID *>(static_cast<const ID *>(
              value ? access.write(root.handle) : access.read(root.handle)));
          valid = id && GS(id->name) == ID_MA &&
                  (!value || (!id->lib && !id->override_library));
          if (valid) {
            auto *material = reinterpret_cast<Material *>(id);
            float *field = property == Property::Color ? &material->r
                           : property == Property::Roughness
                               ? &material->roughness
                               : &material->metallic;
            const size_t count = property == Property::Color ? 4 : 1;
            if (value) {
              journal_admitted = TaskChangeScope::try_record(root.handle, ShadingChange);
              if (journal_admitted) {
                std::memcpy(field, values.data(), count * sizeof(float));
              }
            } else {
              std::memcpy(values.data(), field, count * sizeof(float));
            }
          }
        }
      } // Native lease and lifetime pin leave before waiting or Python
        // reattach.
      if (!waiting.enabled || status != NativeAdmissionStatus::Conflict) {
        break;
      }
      if (waiting.conflicts) {
        ++*waiting.conflicts;
      }
      const auto until =
          std::min(waiting.deadline, std::chrono::steady_clock::now() +
                                         std::chrono::milliseconds(10));
      if (registry.wait_for_change(token, until) ==
          NativeWaitStatus::PinnedCaller) {
        pinned = true;
        break;
      }
    }
  } catch (...) {
    failed = true;
  }
  Py_END_ALLOW_THREADS if (cancelled || timed_out || pinned || failed) {
    PyErr_SetString(
        cancelled   ? PyExc_InterruptedError
        : timed_out ? PyExc_TimeoutError
                    : PyExc_RuntimeError,
        "Material access cancelled, timed out or failed before completion");
    return nullptr;
  }
  if (status != NativeAdmissionStatus::Granted) {
    PyErr_SetString(status == NativeAdmissionStatus::Conflict ||
                            status == NativeAdmissionStatus::Retiring
                        ? PyExc_BlockingIOError
                        : PyExc_ReferenceError,
                    "Material owner is unavailable or expired");
    return nullptr;
  }
  if (!valid) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Material writes require a local ordinary Material");
    return nullptr;
  }
  if (!journal_admitted) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Task change journal cannot admit this material write");
    return nullptr;
  }
  if (value) {
    Py_RETURN_NONE;
  }
  return property == Property::Color
             ? Py_BuildValue("(dddd)", double(values[0]), double(values[1]),
                             double(values[2]), double(values[3]))
             : PyFloat_FromDouble(values[0]);
}
