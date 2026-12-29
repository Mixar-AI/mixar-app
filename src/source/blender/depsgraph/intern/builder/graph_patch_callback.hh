/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdlib>
#include <cstring>
#include <functional>
#include <type_traits>
#include <utility>

namespace blender {
struct Depsgraph;
struct Object;
struct Scene;
struct ID;
struct FCurve;
namespace deg::patch {

struct ReboundDriver {
  ID *cow;
  int index;
  FCurve *curve;
  void operator()(blender::Depsgraph *graph) const;
};

struct ReboundBase {
  int layer;
  Scene *scene;
  Object *object;
  int index;
  bool from_set;
  void operator()(blender::Depsgraph *graph) const;
};

using Evaluation = std::function<void(blender::Depsgraph *)>;

/* Keep access to the actual callable through std::function::target. Never
 * inspect the representation of std::function or call an evaluator to test it. */
struct Witness {
  Evaluation call;
  const void *(*target)(const Evaluation &);
  size_t size;

  template<class F>
  explicit Witness(F fn)
      : call(fn),
        target([](const Evaluation &cb) -> const void * { return cb.target<F>(); }),
        size(std::is_empty_v<F> ? 0 : sizeof(F))
  {
    static_assert(std::is_trivially_copyable_v<F>);
  }
  void operator()(blender::Depsgraph *graph) const
  {
    call(graph);
  }

  template<class T> bool field(size_t offset, T expected) const
  {
    const auto *data = static_cast<const unsigned char *>(target(call));
    return data && offset + sizeof(T) <= size &&
           std::memcmp(data + offset, &expected, sizeof(T)) == 0;
  }
};

inline bool &record_callbacks()
{
  static thread_local bool enabled = [] {
    const char *value = std::getenv("MIXAR_DEG_VERIFY");
    return value && std::strcmp(value, "1") == 0;
  }();
  return enabled;
}

/* No per-operation metadata outside the oracle. Preserve assignment through
 * implicit conversion, including the late geometry-nodes modifier callback. */
struct Callback : Evaluation {
  Callback() = default;
  Callback(std::nullptr_t) : Evaluation(nullptr) {}
  template<class F>
  Callback(F fn) : Evaluation(record_callbacks() ? Evaluation(Witness(fn)) : Evaluation(fn))
  {
  }
};

}  // namespace deg::patch
}  // namespace blender
