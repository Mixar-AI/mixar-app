/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <string>
#include <type_traits>

namespace blender::deg::patch {

inline bool group_link_safe(const void *tree, const void *target, bool loopback)
{
  return !target || (loopback && target == tree);
}

/* No raw structure copies. The same input after a reader walk may have
 * different links, caches, allocator padding and string addresses. */
struct StackRecord {
  std::string bytes;

  template<typename T>
    requires(std::is_arithmetic_v<T> || std::is_enum_v<T>)
  void value(T v)
  {
    bytes.append(reinterpret_cast<const char *>(&v), sizeof(v));
  }
  void name(const char *text)
  {
    bytes.append(text).push_back(0);
  }
  template<typename Modifier> void modifier(const Modifier &md)
  {
    value(md.type);
    value(md.mode);
    name(md.name);
  }
  template<typename Target> void target(const Target *id)
  {
    value(id != nullptr);
    if (id)
      value(id->session_uid);
  }
};

/* All consumers of a removed operation are already in the cut. New edges
 * between replacement owners are safe only if their dependency list is
 * acyclic. A retained source ends a walk. Never recurse on an unbounded chain. */
template<class Owner, class Inputs> bool check_inputs(Owner &owner, Inputs &inputs, int depth = 0)
{
  if (owner.node || owner.checked)
    return true;
  if (depth >= 128 || owner.checking)
    return false;
  owner.checking = true;
  const bool ok = inputs(owner,
                         [&](Owner &source) { return check_inputs(source, inputs, depth + 1); });
  owner.checking = false;
  owner.checked = ok;
  return ok;
}
}  // namespace blender::deg::patch
