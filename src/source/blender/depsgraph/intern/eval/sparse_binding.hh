/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "sparse_layer.hh"

namespace blender::deg::sparse {

/* Advance only on a hit. Disabled originals need not occur in the projection. */
struct Cursor {
  const Layer *layer = nullptr;
  std::size_t index = 0;

  const Binding *next(const ID *id)
  {
    if (layer && index < layer->objects.size() && layer->objects[index].original == id) {
      return &layer->objects[index++];
    }
    return nullptr;
  }
};

/* The scene copy owns a fresh list in original order. A complete, ordered match
 * proves that every base survives filtering and that all back-pointers are bound.
 * On any miss the ordinary repair and filtering passes still run. */
template<class T, class Node = IDNode> struct Remap {
  Cursor cursor;
  T *base = nullptr;
  T *original = nullptr;
  bool matched = true;

  ID *consume(const ID *id)
  {
    T *current = base;
    base = current->next;
    const Binding *row = cursor.next(id);
    if (matched && original && row && original->object == current->object) {
      current->base_orig = original;
      original = original->next;
      Node *node = row->node;
      node->mixar_base = current;
    }
    else {
      matched = false;
    }
    return row ? row->evaluated : nullptr;
  }

  bool complete() const
  {
    return matched && cursor.layer && !original && !base &&
           cursor.index == cursor.layer->objects.size();
  }
};

template<class T> bool same_inputs(const T &a, const T &b)
{
  return a.flag == b.flag && a.flag_from_collection == b.flag_from_collection &&
         a.flag_legacy == b.flag_legacy && a.local_view_bits == b.local_view_bits &&
         a.local_collections_bits == b.local_collections_bits;
}

/* Keep the evaluated object, links and back-pointer. No array or hash invalidation. */
template<class T> void copy_inputs(T &to, const T &from)
{
  to.flag = from.flag;
  to.flag_from_collection = from.flag_from_collection;
  to.flag_legacy = from.flag_legacy;
  to.local_view_bits = from.local_view_bits;
  to.local_collections_bits = from.local_collections_bits;
}

}  // namespace blender::deg::sparse
