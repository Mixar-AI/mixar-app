/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Mixar: invalidation of Python RNA wrappers of freed nodes and node sockets
 * (mixar-backend#2232) and of freed data-blocks (mixar-backend#2205).
 *
 * `Nodes.remove()` only invalidates the single `PointerRNA` wrapper passed to it; every other
 * Python wrapper pointing to that node or to one of its sockets (struct wrappers, property /
 * collection wrappers such as `node.inputs`, and array wrappers such as `socket.default_value`)
 * kept a raw pointer to freed memory. Each RNA struct/property/array wrapper registers its
 * `PointerRNA` slot here when it targets a node or socket; the BKE release hook
 * (`BKE_node_mixar.hh`) clears the slot's raw pointers when that node or socket is freed, so the
 * next access raises `ReferenceError` through upstream's existing validity checks.
 *
 * Data-blocks have the same hole: freeing an ID invalidates only its one cached struct wrapper
 * (`ID::py_instance`). Everything else Python still holds of it kept pointing into the freed ID:
 * property and array wrappers (`ob.modifiers`, `image.size`, and the wrapper behind every
 * `mathutils` view such as `ob.matrix_world`), wrappers of structs the ID owns
 * (`mesh.vertices[0]`, `scene.render`) and bound functions. So every wrapper whose
 * `PointerRNA::owner_id` is set registers here under that ID, and #BPY_id_release, which
 * `BKE_libblock_free_data_py` calls for every freed ID, clears them the same way.
 */

#pragma once

namespace blender {

struct PointerRNA;

/** Install the node/socket release listener (once, at Python RNA start-up). */
void BPy_rna_node_liveness_init();
/** Track `slot` when it points to a node or node socket, or to anything an ID owns (the ID
 * itself included); a pointer without an owner ID is a no-op. */
void BPy_rna_node_liveness_track(PointerRNA *slot);
/** Stop tracking `slot`: before a wrapper's pointer is overwritten (`__init__`) and on
 * deallocation. Safe after the slot was cleared; free for slots that were never tracked. */
void BPy_rna_node_liveness_untrack(PointerRNA *slot);
/** Invalidate every tracked slot keyed under `address`: a node, a socket or an owner ID that is
 * about to be freed. Callable from any thread, without the GIL; never dereferences `address`. */
void BPy_rna_node_liveness_release(const void *address);
/** Forget every tracked slot, when Python RNA shuts down: the wrappers Python's finalization
 * leaks must never be written to by data freed after it. */
void BPy_rna_node_liveness_exit();

}  // namespace blender
