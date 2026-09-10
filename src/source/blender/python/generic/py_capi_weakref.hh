/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <Python.h>

#include <cstddef>
#include <memory>
#include <mutex>
#include <new>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

/**
 * Owned Python weak references grouped by an opaque native owner.
 *
 * Bookkeeping is synchronized independently of the GIL. Callback capsules own
 * their entry/state; detached entries cannot remove a replacement at the same
 * native address. No Python allocation, callback or decref runs under the
 * mutex. Invalidation owns a detached batch, and takes a strong referent
 * reference.
 *
 * This does NOT pin native owners or synchronize RNA pointer reads/writes.
 * Callers must keep an owner alive through add(), and exclude native access
 * during invalidation. Python must be initialized and the calling thread
 * attached for add/release/close. Interpreter finalization must drain callers.
 */
class PyC_WeakRefRegistry {
public:
  using InvalidateFn = void (*)(PyObject *);
  using VisitFn = bool (*)(PyObject *, void *);

private:
  struct Entry {
    void *owner;
    bool detached = false;
    std::size_t pending_adds = 0;
    std::unordered_set<PyObject *> refs;
    explicit Entry(void *owner) : owner(owner) {}
  };

  struct State {
    std::mutex mutex;
    bool open = false;
    std::unordered_map<void *, std::shared_ptr<Entry>> entries;
  };

  struct Callback {
    std::shared_ptr<State> state;
    std::shared_ptr<Entry> entry;
  };

  struct FinishAdd {
    std::shared_ptr<State> state;
    std::shared_ptr<Entry> &entry;
    ~FinishAdd() {
      if (!entry) {
        return;
      }
      std::lock_guard lock(state->mutex);
      --entry->pending_adds;
      if (!entry->detached && entry->refs.empty() && entry->pending_adds == 0) {
        const auto found = state->entries.find(entry->owner);
        if (found != state->entries.end() && found->second == entry) {
          state->entries.erase(found);
        }
        entry->detached = true;
      }
    }
  };

  std::shared_ptr<State> state_ = std::make_shared<State>();
  InvalidateFn invalidate_;
  static constexpr const char *capsule_name = "Mixar.WeakRefRegistry.Callback";

  static void capsule_free(PyObject *capsule) {
    delete static_cast<Callback *>(PyCapsule_GetPointer(capsule, capsule_name));
  }

  static PyObject *referent_freed(PyObject *capsule, PyObject *weakref) {
    auto *callback =
        static_cast<Callback *>(PyCapsule_GetPointer(capsule, capsule_name));
    if (!callback) {
      return nullptr;
    }
    /* Copy before dropping the registry's weakref, which can release its
     * capsule. */
    const auto state = callback->state;
    const auto entry = callback->entry;
    bool owned = false;
    {
      std::lock_guard lock(state->mutex);
      owned = entry->refs.erase(weakref) != 0;
      if (!entry->detached && entry->refs.empty() && entry->pending_adds == 0) {
        const auto found = state->entries.find(entry->owner);
        if (found != state->entries.end() && found->second == entry) {
          state->entries.erase(found);
        }
        entry->detached = true;
      }
    }
    if (owned) {
      Py_DECREF(weakref);
    }
    Py_RETURN_NONE;
  }

  static PyMethodDef *callback_definition() {
    static PyMethodDef definition = {"owner_referent_freed", referent_freed,
                                     METH_O, nullptr};
    return &definition;
  }

  void invalidate_batch(std::unordered_set<PyObject *> &refs) {
    for (PyObject *weakref : refs) {
      PyObject *referent = nullptr;
#if PY_VERSION_HEX >= 0x030d0000
      const int alive = PyWeakref_GetRef(weakref, &referent);
#else
      /* Supported older builds have the GIL; retain before releasing anything.
       */
      referent = PyWeakref_GetObject(weakref);
      const int alive = referent == nullptr ? -1 : referent != Py_None;
      referent = alive == 1 ? Py_NewRef(referent) : nullptr;
#endif
      if (alive == 1) {
        invalidate_(referent);
        Py_DECREF(referent);
      } else if (alive == -1) {
        PyErr_WriteUnraisable(weakref);
      }
      /* Callbacks now see a detached entry with no references to remove. */
      Py_DECREF(weakref);
    }
    refs.clear();
  }

public:
  explicit PyC_WeakRefRegistry(InvalidateFn invalidate)
      : invalidate_(invalidate) {}
  PyC_WeakRefRegistry(const PyC_WeakRefRegistry &) = delete;
  PyC_WeakRefRegistry &operator=(const PyC_WeakRefRegistry &) = delete;

  void open() {
    std::lock_guard lock(state_->mutex);
    state_->open = true;
  }

  bool is_open() const {
    std::lock_guard lock(state_->mutex);
    return state_->open;
  }

  std::size_t owner_count() const {
    std::lock_guard lock(state_->mutex);
    return state_->entries.size();
  }

  /** Return false with a Python exception; the caller must not publish obj. */
  bool add(void *owner, PyObject *obj) {
    std::shared_ptr<Entry> entry;
    FinishAdd finish{state_, entry};
    PyObject *weakref = nullptr;
    try {
      {
        std::lock_guard lock(state_->mutex);
        if (state_->open) {
          auto [item, inserted] = state_->entries.try_emplace(owner);
          if (inserted) {
            try {
              item->second = std::make_shared<Entry>(owner);
            } catch (...) {
              state_->entries.erase(item);
              throw;
            }
          }
          entry = item->second;
          ++entry->pending_adds;
        }
      }
      if (!entry) {
        PyErr_SetString(PyExc_RuntimeError,
                        "RNA weak-reference tracking is closed");
        return false;
      }
      auto callback = std::make_unique<Callback>(Callback{state_, entry});
      PyObject *capsule =
          PyCapsule_New(callback.get(), capsule_name, capsule_free);
      if (capsule) {
        callback.release();
        PyObject *function = PyCFunction_New(callback_definition(), capsule);
        Py_DECREF(capsule);
        if (function) {
          weakref = PyWeakref_NewRef(obj, function);
          Py_DECREF(function);
        }
      }
      bool accepted = false;
      if (weakref) {
        std::lock_guard lock(state_->mutex);
        if (state_->open && !entry->detached) {
          entry->refs.insert(weakref);
          accepted = true;
        }
      }
      if (accepted) {
        return true;
      }
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_ReferenceError,
                        "RNA owner retired during wrapper creation");
      }
    } catch (const std::bad_alloc &) {
      PyErr_NoMemory();
    }
    Py_XDECREF(weakref);
    return false;
  }

  void release(void *owner) {
    std::unordered_set<PyObject *> refs;
    {
      std::lock_guard lock(state_->mutex);
      const auto found = state_->entries.find(owner);
      if (found == state_->entries.end()) {
        return;
      }
      found->second->detached = true;
      refs.swap(found->second->refs);
      state_->entries.erase(found);
    }
    invalidate_batch(refs);
  }

  /** Visit a snapshot without consuming owner tracking. The callback must not
   * throw C++ exceptions; false propagates its Python exception. New registrations
   * are excluded, including replacements at the same owner address. Callers own
   * native exclusion; this method only protects Python reference ownership. */
  bool visit(void *owner, VisitFn callback, void *userdata) {
    std::vector<PyObject *> refs;
    try {
      std::lock_guard lock(state_->mutex);
      const auto found = state_->entries.find(owner);
      if (found == state_->entries.end()) {
        return true;
      }
      // Allocate before taking references. Incref cannot invoke Python; all
      // decrefs and callbacks run after releasing the registry mutex.
      refs.reserve(found->second->refs.size());
      for (PyObject *ref : found->second->refs) {
        refs.push_back(Py_NewRef(ref));
      }
    } catch (const std::bad_alloc &) {
      PyErr_NoMemory();
      return false;
    }
    bool ok = true;
    for (PyObject *ref : refs) {
      PyObject *referent = nullptr;
#if PY_VERSION_HEX >= 0x030d0000
      const int alive = PyWeakref_GetRef(ref, &referent);
#else
      referent = PyWeakref_GetObject(ref);
      const int alive = referent == nullptr ? -1 : referent != Py_None;
      referent = alive == 1 ? Py_NewRef(referent) : nullptr;
#endif
      ok = alive != -1 && (alive == 0 || callback(referent, userdata));
      if (!ok && !PyErr_Occurred()) {
        PyErr_SetString(PyExc_RuntimeError, "RNA weak-reference visitor failed");
      }
      PyObject *error_type, *error_value, *error_traceback;
      PyErr_Fetch(&error_type, &error_value, &error_traceback);
      Py_XDECREF(referent);
      PyErr_Restore(error_type, error_value, error_traceback);
      if (!ok) {
        break;
      }
    }
    PyObject *error_type, *error_value, *error_traceback;
    PyErr_Fetch(&error_type, &error_value, &error_traceback);
    for (PyObject *ref : refs) {
      Py_DECREF(ref);
    }
    PyErr_Restore(error_type, error_value, error_traceback);
    return ok;
  }

  /** Drain before interpreter finalization; no destructor may call Python. */
  void close() {
    std::unordered_map<void *, std::shared_ptr<Entry>> entries;
    {
      std::lock_guard lock(state_->mutex);
      state_->open = false;
      entries.swap(state_->entries);
      for (auto &[owner, entry] : entries) {
        entry->detached = true;
      }
    }
    for (auto &[owner, entry] : entries) {
      std::unordered_set<PyObject *> refs;
      {
        std::lock_guard lock(state_->mutex);
        refs.swap(entry->refs);
      }
      invalidate_batch(refs);
    }
  }
};
