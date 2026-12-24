/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {

/* GHOST may deliver a synchronous size notification between allocating the
 * island and attaching its pill. Never pump events against a partial pair. */
struct BubbleOpenScope {
  static inline thread_local int depth = 0;
  BubbleOpenScope() { ++depth; }
  ~BubbleOpenScope() { --depth; }
};

}  // namespace blender
