/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <cstdint>
#include <compare>
#include <string>
#include <string_view>
#include <tuple>
#include <unordered_set>
#include <vector>

namespace blender::deg::patch {

/* Local references intern the endpoint keys. Neither allocation addresses nor
 * positions in the builder's operation array participate in comparisons. */
struct OperationKeyRecord {
  uint32_t uid;
  int component, opcode, tag;
  std::string names;

  OperationKeyRecord(uint32_t owner, int type, std::string_view component_name,
                     int code, std::string_view operation_name, int name_tag)
      : uid(owner), component(type), opcode(code), tag(name_tag), names(component_name)
  {
    names.push_back('\0');
    names.append(operation_name);
  }
  auto operator<=>(const OperationKeyRecord &) const = default;
};

struct Incidence {
  const OperationKeyRecord *other;
  std::string_view label;
  int flags;
  bool incoming;

  auto fields() const { return std::tie(incoming, *other, flags, label); }
};

struct OperationRecord {
  OperationKeyRecord key;
  int flags;
  bool entry, exit, noop;
  std::vector<Incidence> edges;

  /* Sequence equality is over surviving endpoints. Insertion before an
   * existing prerequisite must not renumber the rest of the certificate. */
  template<class Set, class Reorder>
  bool compare(const OperationRecord &other, const Set &departing, const Set &arriving,
               Reorder reorder) const
  {
    if (key != other.key || flags != other.flags || entry != other.entry ||
        exit != other.exit || noop != other.noop)
      return false;
    auto a = edges.begin(), b = other.edges.begin();
    for (;;) {
      while (a != edges.end() && departing.contains(a->other->uid))
        ++a;
      while (b != other.edges.end() && arriving.contains(b->other->uid))
        ++b;
      if (a == edges.end() || b == other.edges.end())
        return a == edges.end() && b == other.edges.end();
      if (a->fields() != b->fields()) {
        if (a->incoming || b->incoming)
          return false;
        /* Only an explicit, prevalidated stock fan-out can admit a permutation. */
        auto tail = [](auto i, auto end, const Set &skip) {
          std::vector<Incidence> result;
          for (; i != end; ++i)
            if (!skip.contains(i->other->uid))
              result.push_back(*i);
          std::sort(result.begin(), result.end(), [](const auto &x, const auto &y) {
            return x.fields() < y.fields();
          });
          return result;
        };
        const auto left = tail(a, edges.end(), departing);
        const auto right = tail(b, other.edges.end(), arriving);
        return std::equal(left.begin(), left.end(), right.begin(), right.end(),
                          [](const auto &x, const auto &y) { return x.fields() == y.fields(); }) &&
               reorder(other);
      }
      ++a;
      ++b;
    }
  }
};

struct Certificate {
  /* UID zero is reserved for the time source. */
  OperationRecord time{{0, 0, "", 0, "", 0}, 0, false, false, false, {}};
  /* Reserve the entire operation table before taking any key address. */
  std::vector<OperationRecord> operations;
  std::unordered_set<std::string> labels;
  Certificate() = default;
  Certificate(const Certificate &) = delete;
  Certificate &operator=(const Certificate &) = delete;

  /* Logical payload excludes container overhead, unused capacity and
   * allocation rounding. Names count once per operation, labels once per graph. */
  size_t payload() const
  {
    size_t bytes = operations.size() * sizeof(OperationRecord);
    for (const auto &op : operations)
      bytes += op.key.names.size() + op.edges.size() * sizeof(Incidence);
    for (const auto &label : labels)
      bytes += label.size();
    return bytes + time.edges.size() * sizeof(Incidence);
  }

  void clear()
  {
    time.edges.clear();
    operations.clear();
    labels.clear();
  }
};

struct OwnerRecord {
  std::string metadata;
  std::vector<OperationRecord *> operations;

  bool canonicalize()
  {
    std::sort(operations.begin(), operations.end(), [](const auto *a, const auto *b) {
      return a->key < b->key;
    });
    for (size_t i = 1; i < operations.size(); ++i)
      if (operations[i - 1]->key == operations[i]->key)
        return false;
    return true;
  }

  template<class Set, class Reorder>
  bool compare(const OwnerRecord &other, const Set &departing, const Set &arriving,
               Reorder reorder) const
  {
    if (metadata != other.metadata || operations.size() != other.operations.size())
      return false;
    for (size_t i = 0; i < operations.size(); ++i)
      if (!operations[i]->compare(*other.operations[i], departing, arriving, reorder))
        return false;
    return true;
  }
  template<class Set>
  bool matches(const OwnerRecord &other, const Set &departing, const Set &arriving) const
  {
    return compare(other, departing, arriving, [](const auto &) { return false; });
  }
};
}  // namespace blender::deg::patch
