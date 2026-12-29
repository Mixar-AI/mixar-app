/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Included in add_element_impl. Recreate the polymorphic object against
 * the retained wrapper, never move a reference to a temporary wrapper.
 * Constructor order is independent of sibling sorting and bone parenting. */
  if (!bindings_.is_empty() && !binding_error_) {
    if (te->creation_index >= bindings_.size()) {
      binding_error_ = true;
    }
    else {
      TreeElement &old = *bindings_[te->creation_index];
      if (old.store_elem->type != type || old.index != index ||
          old.store_elem->id != persistent_dataptr ||
          ((old.flag | te->flag) & (TE_DRAGGING | TE_FREE_NAME)))
      {
        binding_error_ = true;
      }
      else {
        old.directdata = nullptr;
        old.abstract_element = construct_fn(old);
        old.abstract_element->display_ = space_outliner_.runtime->tree_display.get();
      }
    }
  }
