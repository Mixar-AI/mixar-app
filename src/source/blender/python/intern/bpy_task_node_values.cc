/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "bpy_task_node.hh"
#include "bpy_task_creation.hh"
#include "BKE_mixar_node_lifetime.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_node.hh"
#include "BLI_listbase.h"
#include "BLI_mixar_task_changes.hh"
#include "DNA_material_types.h"
#include "DNA_node_types.h"
#include "RNA_types.hh"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <limits>

namespace {
using namespace blender::mixar::parallel;
enum class Failure { None, Stale, Protected, Unsupported, Untracked };

bool number(PyObject *value, float &out) {
  if (!PyFloat_CheckExact(value) && !PyLong_CheckExact(value) && !PyBool_Check(value)) {
    PyErr_SetString(PyExc_TypeError, "Socket values require exact numbers");
    return false;
  }
  const double input = PyFloat_AsDouble(value);
  if (PyErr_Occurred()) { return false; }
  if (!std::isfinite(input) || std::abs(input) > std::numeric_limits<float>::max()) {
    PyErr_SetString(PyExc_ValueError, "Socket value is outside finite float range");
    return false;
  }
  out = float(input);
  return true;
}
bool inputs(PyObject *value, const BPYTaskNodeRoot &root, std::array<float, 4> &values) {
  const int count = root.numeric_components;
  if (count == 1) {
    if (!number(value, values[0])) { return false; }
    if (root.numeric_subtype == PROP_UNSIGNED) { values[0] = std::max(0.0f, values[0]); }
    return true;
  }
  if (!PyTuple_CheckExact(value) && !PyList_CheckExact(value)) {
    PyErr_SetString(PyExc_TypeError, "Socket array requires an exact list or tuple");
    return false;
  }
  PyObject *copy = PySequence_Tuple(value);
  if (!copy) { return false; }
  bool valid = PyTuple_GET_SIZE(copy) == count;
  if (!valid) { PyErr_Format(PyExc_ValueError, "Socket array requires %d values", count); }
  for (int i = 0; valid && i < count; ++i) {
    valid = number(PyTuple_GET_ITEM(copy, i), values[i]);
    if (root.numeric_type == SOCK_RGBA) { values[i] = std::max(0.0f, values[i]); }
  }
  Py_DECREF(copy);
  return valid;
}
bool current(const BPYTaskNodeRoot &root, NodeElementKind kind) {
  return root.address && BKE_mixar_node_elements().resolve_owned(
      root.token, root.owner->handle.resource, kind) == root.address;
}
struct Field {
  float *data = nullptr, *soft_min = nullptr, *soft_max = nullptr;
};
Field field(const BPYTaskNodeRoot &root, const Material &material, Failure &failure) {
  // Immutable records can be inspected off Main. Native pointers cannot be
  // dereferenced until their token, owner tree and current membership agree.
  const auto *collection = root.parent;
  const auto *node_root = collection ? collection->parent : nullptr;
  const auto *nodes = node_root ? node_root->parent : nullptr;
  const auto *tree_root = nodes ? nodes->parent : nullptr;
  failure = Failure::Stale;
  if (!collection || (collection->view != BPYTaskNodeView::Outputs &&
                     collection->view != BPYTaskNodeView::Inputs) || !node_root ||
      node_root->view != BPYTaskNodeView::Node || !nodes || nodes->view != BPYTaskNodeView::Nodes || !tree_root ||
      tree_root->view != BPYTaskNodeView::Tree || !current(*tree_root, NodeElementKind::Tree) ||
      material.nodetree != tree_root->address || !current(*node_root, NodeElementKind::Node) ||
      !current(root, NodeElementKind::Socket)) { return {}; }
  auto *tree = material.nodetree;
  if (BLI_findindex(&tree->nodes, node_root->address) < 0) { return {}; }
  auto *node = static_cast<bNode *>(node_root->address);
  const auto *sockets = collection->view == BPYTaskNodeView::Inputs ? &node->inputs : &node->outputs;
  if (BLI_findindex(sockets, root.address) < 0) { return {}; }
  auto *socket = static_cast<bNodeSocket *>(root.address);
  if (node->typeinfo != root.numeric_node_type || socket->typeinfo != root.numeric_socket_type ||
      !socket->typeinfo || !socket->default_value ||
      socket->type != root.numeric_type || socket->typeinfo->type != root.numeric_type ||
      socket->typeinfo->subtype != root.numeric_subtype) { return {}; }
  failure = Failure::Unsupported;
  if (socket->typeinfo->ext_socket.data || socket->typeinfo->ext_socket.call) { return {}; }
  LISTBASE_FOREACH (const bNode *, item, &tree->nodes) {
    if (!item->typeinfo || item->typeinfo->rna_ext.data || item->typeinfo->rna_ext.call ||
        item->typeinfo->initfunc_api || item->typeinfo->freefunc_api || item->typeinfo->copyfunc_api) {
      return {};
    }
  }
  if (root.numeric_type == SOCK_FLOAT) {
    auto *value = static_cast<bNodeSocketValueFloat *>(socket->default_value);
    failure = Failure::None;
    return {&value->value, &value->min, &value->max};
  }
  if (root.numeric_type == SOCK_VECTOR) {
    auto *value = static_cast<bNodeSocketValueVector *>(socket->default_value);
    if (value->dimensions != root.numeric_components) { failure = Failure::Stale; return {}; }
    failure = Failure::None;
    return {value->value, &value->min, &value->max};
  }
  failure = Failure::None;
  return {static_cast<bNodeSocketValueRGBA *>(socket->default_value)->value};
}
struct WriterLease {
  BPYTaskNodeValueActivity *activity;
  explicit WriterLease(BPYTaskNodeValueActivity *value) : activity(value) {
    if (!activity) { return; }
    const unsigned active = activity->writers.fetch_add(1) + 1;
    unsigned peak = activity->peak_writers.load();
    while (peak < active && !activity->peak_writers.compare_exchange_weak(peak, active)) {}
  }
  ~WriterLease() { if (activity) { activity->writers.fetch_sub(1); } }
};
} // namespace

PyObject *BPY_task_node_values(const BPYTaskNodeRoot &root, PyObject *value) {
  auto &scope = *BPY_task_material_scope();
  const auto waiting = scope.waiting;
  const auto epoch = scope.creation.epoch;
  auto &activity = *scope.creation.materials->nodes->activity;
  std::array<float, 4> values{};
  if (value && !inputs(value, root, values)) { return nullptr; }
  NativeAdmissionStatus status = NativeAdmissionStatus::Conflict;
  Failure failure = Failure::None;
  bool cancelled = false, timed_out = false, pinned = false, failed = false;
  Py_BEGIN_ALLOW_THREADS try {
    auto &registry = BKE_mixar_task_access_registry();
    while (true) {
      cancelled = waiting.cancelled && waiting.cancelled->load();
      timed_out = waiting.enabled && std::chrono::steady_clock::now() >= waiting.deadline;
      if (cancelled || timed_out) { break; }
      const auto changed = registry.change_token();
      {
        NativeAccess access(registry, epoch, {{root.owner->handle.resource,
                            value ? AccessMode::Write : AccessMode::Read}});
        status = access.status();
        if (access) {
          WriterLease interval(value ? &activity : nullptr);
          const auto *id = static_cast<const ID *>(value ? access.write(root.owner->handle) :
                                                          access.read(root.owner->handle));
          failure = Failure::Stale;
          if (id && GS(id->name) == ID_MA) {
            if (value && (id->lib || id->override_library)) { failure = Failure::Protected; }
            else if (const Field storage = field(root, *reinterpret_cast<const Material *>(id), failure); storage.data) {
              const size_t bytes = size_t(root.numeric_components) * sizeof(float);
              if (value) {
                if (!TaskChangeScope::try_record(root.owner->handle, ShadingChange | NodeValueChange)) {
                  failure = Failure::Untracked;
                } else {
                  // RNA's dynamic range callback repairs inverted soft bounds
                  // on assignment. It does not clamp to those UI bounds.
                  if (storage.soft_max && *storage.soft_max < *storage.soft_min) {
                    *storage.soft_max = *storage.soft_min;
                  }
                  std::memcpy(storage.data, values.data(), bytes);
                  root.numeric_dirty.store(true);
                  ++activity.writes;
                }
              } else {
                std::memcpy(values.data(), storage.data, bytes);
                ++activity.reads;
              }
            }
          }
        }
      } // Release native ownership before waiting or reattaching Python.
      if (!waiting.enabled || !native_admission_is_transient(status)) { break; }
      if (waiting.conflicts) { ++*waiting.conflicts; }
      if (registry.wait_for_change(changed, std::min(waiting.deadline,
              std::chrono::steady_clock::now() + std::chrono::milliseconds(10))) == NativeWaitStatus::PinnedCaller) {
        pinned = true;
        break;
      }
    }
  } catch (...) { failed = true; }
  Py_END_ALLOW_THREADS
  if (cancelled || timed_out || pinned || failed) {
    PyErr_SetString(cancelled ? PyExc_InterruptedError : timed_out ? PyExc_TimeoutError : PyExc_RuntimeError,
                    "Socket access cancelled, timed out or failed");
    return nullptr;
  }
  if (status != NativeAdmissionStatus::Granted) {
    PyErr_SetString(status == NativeAdmissionStatus::Conflict || status == NativeAdmissionStatus::Retiring ?
                        PyExc_BlockingIOError : PyExc_ReferenceError, "Socket owner is unavailable or expired");
    return nullptr;
  }
  if (failure != Failure::None) {
    PyErr_SetString(failure == Failure::Stale ? PyExc_ReferenceError : PyExc_RuntimeError,
                    failure == Failure::Stale ? "Socket binding expired, changed type or moved owner" :
                    failure == Failure::Protected ? "Socket writes require a local ordinary Material" :
                    failure == Failure::Untracked ? "Socket change journal cannot track this write" :
                    "Socket storage or callbacks are outside native task access");
    return nullptr;
  }
  if (value) { Py_RETURN_NONE; }
  if (root.numeric_components == 1) { return PyFloat_FromDouble(values[0]); }
  PyObject *result = PyTuple_New(root.numeric_components);
  if (!result) { return nullptr; }
  for (int i = 0; i < root.numeric_components; ++i) {
    PyObject *item = PyFloat_FromDouble(values[i]);
    if (!item) { Py_DECREF(result); return nullptr; }
    PyTuple_SET_ITEM(result, i, item);
  }
  return result;
}

bool BPYTaskNodeValueActivity::append_result(PyObject *result) const {
  PyObject *value = Py_BuildValue("{s:K,s:K,s:I,s:I}", "reads", (unsigned long long)reads.load(),
      "writes", (unsigned long long)writes.load(), "peak_writer_leases", peak_writers.load(),
      "remaining_writer_leases", writers.load());
  if (!value) { return false; }
  const bool valid = PyDict_SetItemString(result, "native_node_values", value) == 0;
  Py_DECREF(value);
  if (!valid) { return false; }
  value = Py_BuildValue("{s:K,s:K,s:K,s:I,s:I}", "calls", (unsigned long long)link_calls.load(),
      "removed", (unsigned long long)removed_links.load(), "freed", (unsigned long long)freed_links.load(),
      "peak_writer_leases", peak_link_writers.load(), "remaining_writer_leases", link_writers.load());
  if (!value) { return false; }
  const bool links_valid = PyDict_SetItemString(result, "native_node_links", value) == 0;
  Py_DECREF(value);
  return links_valid;
}
