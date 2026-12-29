/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included in MoveComparison. SDNA supplies nested struct, list and array
 * slots. Only the writer's discriminants can identify a void pointer as an
 * ID edge or a raw array as pointers. Never infer either from its bytes. */
bool owned_fields(int type, int64_t at)
{
  char *a = x.data() + at;
  const char *b = y.data() + at;
  /* A zero-count allocation has no BHead. The corresponding direct linker
   * discards that storage. Nonempty arrays still need the ordinary pairing. */
  auto empty = [&](int offset, int length) {
    if (!read_value<int>(a + length) && !read_value<int>(b + length)) {
      memcpy(a + offset, b + offset, 8);
      handled.append(offset);
    }
  };
  if (type == dna::sdna_struct_id_get<NodesModifierData>()) {
    empty(offsetof(NodesModifierData, bakes), offsetof(NodesModifierData, bakes_num));
  }
  if (type == dna::sdna_struct_id_get<bNodeTree>()) {
    empty(offsetof(bNodeTree, nested_node_refs), offsetof(bNodeTree, nested_node_refs_num));
  }
  if (type != dna::sdna_struct_id_get<IDProperty>()) {
    return true;
  }
  constexpr int off = offsetof(IDProperty, data) + offsetof(IDPropertyData, pointer);
  constexpr int length = offsetof(IDProperty, len);
  const auto kind = read_value<decltype(IDProperty::type)>(a + offsetof(IDProperty, type));
  const auto subtype = read_value<decltype(IDProperty::subtype)>(a + offsetof(IDProperty, subtype));
  if (kind != read_value<decltype(IDProperty::type)>(b + offsetof(IDProperty, type)) ||
      subtype != read_value<decltype(IDProperty::subtype)>(b + offsetof(IDProperty, subtype)))
  {
    return false;
  }
  if (kind == IDP_ID) {
    handled.append(off);
    return pointer(at + off, ids);
  }
  if (kind == IDP_ARRAY || kind == IDP_IDPARRAY || kind == IDP_STRING) {
    const int count = read_value<int>(a + length);
    if (count < 0 || count != read_value<int>(b + length)) {
      return false;
    }
    /* IDP_DirectLink* reconstructs capacity from len. Preserve the entire
     * written payload, including byte strings, defaults and UI metadata. */
    constexpr int capacity = offsetof(IDProperty, totallen);
    memcpy(a + capacity, b + capacity, sizeof(IDProperty::totallen));
    empty(off, length);
    if (count && kind == IDP_ARRAY && subtype == IDP_GROUP) {
      return array(at + off, count, data);
    }
  }
  return true;
}
