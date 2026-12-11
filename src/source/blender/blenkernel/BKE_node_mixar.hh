/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Mixar: a release hook for `bNode` and `bNodeSocket` structs (mixar-backend#2232).
 *
 * Python RNA wrappers of nodes and node sockets (as well as property and array wrappers targeting
 * them) hold raw pointers in `PointerRNA::data`. The listener is told the address of every `bNode`
 * and `bNodeSocket` just before it is freed, so wrappers of that address can be invalidated
 * instead of reading or writing freed memory. The listener may run on any thread and must not
 * dereference the address.
 */

#pragma once

namespace blender::bke {

/** Install (or clear, with nullptr) the single release listener. */
void node_mixar_release_listener_set(void (*listener)(const void *address));

}  // namespace blender::bke
