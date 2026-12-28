/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Graph extraction and window bindings use layer names. Keep every live
 * layer allocation when both lists have exactly the same ordered names. */
template<class Layers> bool matching_layers(const Layers &a, const Layers &b)
{
  if (a.is_single() && b.is_single()) {
    return STREQ(a.first()->name, b.first()->name);
  }
  if constexpr (requires { a.first()->next; }) {
    auto *x = a.first(), *y = b.first();
    if (!x || !y) {
      return false;
    }
    while (x && y) {
      if (!STREQ(x->name, y->name)) {
        return false;
      }
      x = x->next;
      y = y->next;
    }
    return !x && !y;
  }
  return false;
}

/* The Scene swap exchanged both lists. Exchange each layer's entire
 * payload including its runtime, preserving the allocation's neighbours. */
template<class Layers> void restore_layers(Layers &incoming, Layers &outgoing)
{
  if constexpr (requires { incoming.first()->next; }) {
    auto *retained = outgoing.first();
    for (auto *fresh = incoming.first(); fresh; fresh = fresh->next) {
      std::swap(*fresh, *retained);
      std::swap(fresh->next, retained->next);
      std::swap(fresh->prev, retained->prev);
      retained = retained->next;
    }
  }
  else {
    std::swap(*incoming.first(), *outgoing.first());
  }
  std::swap(incoming, outgoing);
}
