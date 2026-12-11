/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Mixar: invalidation of Python RNA wrappers of freed nodes and node sockets
 * (mixar-backend#2232).
 *
 * `Nodes.remove()` only invalidates the single `PointerRNA` wrapper passed to it; every other
 * Python wrapper pointing to that node or to one of its sockets (struct wrappers, property /
 * collection wrappers such as `node.inputs`, and array wrappers such as `socket.default_value`)
 * kept a raw pointer to freed memory. Each RNA struct/property/array wrapper registers its
 * `PointerRNA` slot here when it targets a node or socket; the BKE release hook
 * (`BKE_node_mixar.hh`) clears the slot's raw pointers when that node or socket is freed, so the
 * next access raises `ReferenceError` through upstream's existing validity checks.
 */

#pragma once

namespace blender {

struct PointerRNA;

/** Install the node/socket release listener (once, at Python RNA start-up). */
void BPy_rna_node_liveness_init();
/** Track `slot` when it points to a node or node socket; any other pointer is a no-op. */
void BPy_rna_node_liveness_track(PointerRNA *slot);
/** Stop tracking `slot`: before a wrapper's pointer is overwritten (`__init__`) and on
 * deallocation. Safe after the slot was cleared; free for slots that are not nodes or sockets. */
void BPy_rna_node_liveness_untrack(PointerRNA *slot);

}  // namespace blender
