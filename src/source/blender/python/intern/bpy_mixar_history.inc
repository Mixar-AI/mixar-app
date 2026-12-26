/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_mixar_scene.inc"

/* Only local objects have unique names. Keep their original traversal order
 * until a consumer actually needs a name lookup. Insert in the same order as
 * capture so that the Python diff also observes the same iteration order. */
static void index_history(Snapshot &state)
{
  if (state.lazy) {
    UndoProfile timer;
    for (auto &entry : state.linear) {
      state.rows.add_overwrite(entry.first, entry.second);
    }
    decltype(state.linear){}.swap(state.linear);
    state.lazy = state.ordered = false;
    timer.mark("history_index");
  }
}

/* A depsgraph wave can ask for a single object immediately after every walk.
 * An ordinal is only a hint. Never retain a name or pointer across captures.
 * Bound scans for unrelated queries, then use the ordinary diff index. */
static const Row *history_row(Snapshot &state, const char *name)
{
  if (state.lazy) {
    UndoProfile timer;
    static const bool disable_hint = [] {
      const char *value = std::getenv("MIXAR_UNDO_WALK");
      return value && std::strcmp(value, "0") == 0;
    }();
    if (!disable_hint) {
      static thread_local size_t hint = 0;
      if (hint < state.linear.size() && state.linear[hint].first == name) {
        timer.mark("history_hint");
        return &state.linear[hint].second;
      }
      if (++state.misses <= 2) {
        for (size_t i = 0; i < state.linear.size(); ++i) {
          if (state.linear[i].first == name) {
            hint = i;
            timer.mark("history_scan");
            return &state.linear[i].second;
          }
        }
        return nullptr;
      }
    }
    index_history(state);
  }
  return state.rows.lookup_ptr(name);
}

static PyObject *history_snapshot(Main &main, Scene *scene)
{
  static const bool disable_probe = [] {
    const char *value = std::getenv("MIXAR_UNDO_PAGE_PROBE");
    return value && std::strcmp(value, "0") == 0;
  }();
  if (!main.libraries.is_empty() || disable_probe) {
    return objects(main, scene);
  }
  UndoProfile timer;
  PyObject *fast = ordered_history(main, *scene);
  timer.mark("history_capture");
  static const bool verify = [] {
    const char *value = std::getenv("MIXAR_UNDO_VERIFY");
    return value && std::strcmp(value, "1") == 0;
  }();
  if (!fast || !verify) {
    return fast;
  }
  PyObject *full = objects(main, scene);
  if (full) {
    Snapshot &a = *unwrap(PyTuple_GET_ITEM(fast, 0));
    Snapshot &b = *unwrap(PyTuple_GET_ITEM(full, 0));
    bool equal = history_row(a, "") == nullptr;
    if (!a.linear.empty()) {
      const auto &entry = a.linear.back();
      equal &= history_row(a, entry.first.c_str()) == &entry.second;
      equal &= history_row(a, entry.first.c_str()) == &entry.second;
    }
    index_history(a);
    equal &= a.rows.size() == b.rows.size() && a.materials.size() == b.materials.size() &&
                 PyObject_RichCompareBool(
                     PyTuple_GET_ITEM(fast, 1), PyTuple_GET_ITEM(full, 1), Py_EQ) == 1;
    for (const auto item : a.rows.items()) {
      const Row *other = b.rows.lookup_ptr(item.key);
      const Row &row = item.value;
      equal &= other && row.uid == other->uid && row.type == other->type &&
               row.slots == other->slots && row.mesh == other->mesh && row.detail == other->detail &&
               !memcmp(row.transform.data(), other->transform.data(), sizeof(row.transform));
    }
    for (const auto item : a.materials.items()) {
      equal &= b.materials.lookup_default(item.key, -1) == item.value;
    }
    std::fprintf(stderr, "UNDO_HISTORY_SNAPSHOT result=%s\n", equal ? "ok" : "mismatch");
  }
  Py_DECREF(fast);
  return full;
}
