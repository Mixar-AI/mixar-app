/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Only direct layer collections and object descendants contribute here.
 * Keep Blender's collection representative while the active layer is stable.
 * Object ties go to the first in preorder, the reverse of the UID chain. */
static bool mixar_merged_objects(MixarTree *idx,
                                 TreeElement *owner,
                                 const TreeViewContext &tvc,
                                 ui::Block *block,
                                 int xmax,
                                 int *x,
                                 int y,
                                 float alpha,
                                 int &width)
{
  if (!idx || !idx->simple || TREESTORE(owner)->type != TSE_LAYER_COLLECTION ||
      tvc.layer_collection != idx->icon_layer)
  {
    return false;
  }
  auto *groups = idx->groups.lookup_ptr(owner);
  if (!groups) {
    return false;
  }
  TreeElement *active = nullptr;
  if (tvc.obact) {
    for (TreeElement *te = idx->objects.lookup_default(tvc.obact->id.session_uid, nullptr); te;
         te = te->previous_occurrence)
    {
      for (TreeElement *parent = te->parent; parent; parent = parent->parent) {
        if (parent == owner) {
          active = te;
          break;
        }
      }
    }
  }
  for (auto &group : *groups) {
    TreeElement *icon = group.first;
    eOLDrawState state = OL_DRAWSEL_NONE;
    if (TREESTORE(icon)->type == TSE_LAYER_COLLECTION) {
      icon = group.icon;
      state = tree_element_type_active_state_get(tvc, icon, TREESTORE(icon));
    }
    else if (active && tree_element_id_type_to_index(active) == group.slot) {
      icon = active;
      state = OL_DRAWSEL_NORMAL;
    }
    TreeElement *old = group.icon;
    old->flag &= ~(TE_ICONROW | TE_ICONROW_MERGED);
    old->xs = old->ys = old->xend = 0;
    outliner_draw_iconrow_doit(block, icon, xmax, x, y, alpha, state, group.count);
    group.icon = icon;
    width = std::max(width, int(icon->xend));
  }
  return true;
}
