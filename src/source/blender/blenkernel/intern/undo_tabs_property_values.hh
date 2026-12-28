/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included in PropertyPatch. Pending graph entries can retain references into
 * property storage. Only numeric leaves at verified current addresses can be
 * published without replacing a tree. Compare all other bytes, including UI. */
struct Numeric {
  char *dst;
  std::vector<char> bytes;
};
std::vector<Numeric> numbers;

bool numeric_only(const PropertySlice &before, const PropertySlice &after)
{
  if (before.custom != after.custom || before.system != after.system ||
      before.custom != *dst_custom || before.system != *dst_system ||
      before.blocks.size() != after.blocks.size())
  {
    return false;
  }
  struct Leaf {
    char *dst;
    size_t offset, size;
  };
  std::unordered_map<uint64_t, Leaf> leaves;
  auto collect = [&](auto &self, IDProperty *p, int depth) -> void {
    if (!p || depth > 128) {
      return;
    }
    if (p->type == IDP_GROUP) {
      for (IDProperty &child : p->data.group) {
        self(self, &child, depth + 1);
      }
      return;
    }
    const int kind = p->type == IDP_ARRAY ? int(p->subtype) : int(p->type);
    if (kind != IDP_DOUBLE && kind != IDP_FLOAT && kind != IDP_INT && kind != IDP_BOOLEAN) {
      return;
    }
    if (p->type == IDP_ARRAY) {
      if (p->len > 0 && p->data.pointer) {
        const size_t stride = kind == IDP_DOUBLE ? 8 : kind == IDP_BOOLEAN ? 1 : 4;
        leaves.emplace(uint64_t(p->data.pointer),
                       Leaf{static_cast<char *>(p->data.pointer), 0, stride * size_t(p->len)});
      }
      return;
    }
    const size_t offset = offsetof(IDProperty, data) + offsetof(IDPropertyData, val);
    leaves.emplace(uint64_t(p), Leaf{reinterpret_cast<char *>(p) + offset, offset,
                                     kind == IDP_DOUBLE ? 8u : 4u});
  };
  collect(collect, *dst_custom, 0);
  collect(collect, *dst_system, 0);
  std::vector<Numeric> pending;
  for (size_t i = 0; i < before.blocks.size(); ++i) {
    const auto &a = before.blocks[i], &b = after.blocks[i];
    if (a.old != b.old || a.sdna != b.sdna || a.code != b.code || a.len != b.len || a.nr != b.nr ||
        a.data_at != b.data_at)
    {
      return false;
    }
    if (ValuePlan::equal(before.stream, after.stream, a.data_at, a.len)) {
      continue;
    }
    const auto it = leaves.find(a.old);
    if (it == leaves.end()) {
      return false;
    }
    const auto [dst, offset, size] = it->second;
    const bool scalar = a.len == sizeof(IDProperty) && a.nr == 1 &&
                        a.sdna == dna::sdna_struct_id_get<IDProperty>();
    const bool array = size_t(a.len) == size && a.sdna == 0;
    if (!(offset ? scalar : array) || offset + size > size_t(a.len) ||
        !ValuePlan::equal(before.stream, after.stream, a.data_at, offset) ||
        !ValuePlan::equal(before.stream, after.stream, a.data_at + offset + size,
                          a.len - offset - size))
    {
      return false;
    }
    std::vector<char> bytes(size);
    if (!before.stream.read(a.data_at + offset, bytes.data(), size) ||
        memcmp(bytes.data(), dst, size) ||
        !after.stream.read(b.data_at + offset, bytes.data(), size))
    {
      return false;
    }
    pending.push_back({dst, std::move(bytes)});
  }
  numbers = std::move(pending);
  return !numbers.empty();
}
