/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

static MixarTree *mixar_slice(const SpaceOutliner *space)
{
  MixarTree *idx = space->runtime->index.get();
  return idx && idx->sliced ? idx : nullptr;
}

/* Keep ancestors of the first visible row for inherited restriction states,
 * indentation and line endpoints. Never splice the tree, even during draw. */
struct MixarSiblings {
  struct Iterator {
    TreeElement *te;
    int end;
    TreeElement &operator*() const
    {
      return *te;
    }
    void operator++()
    {
      te = te->next;
    }
    bool operator!=(std::nullptr_t) const
    {
      return te && (end < 0 || te->row_index < end);
    }
  };
  Iterator start;
  Iterator begin() const
  {
    return start;
  }
  std::nullptr_t end() const
  {
    return nullptr;
  }
};

static MixarSiblings mixar_siblings(const SpaceOutliner *space, ListBaseT<TreeElement> &list)
{
  TreeElement *te = list.first();
  const MixarTree *idx = mixar_slice(space);
  if (!idx || !te) {
    return {{te, -1}};
  }
  if (idx->first >= idx->rows.size() || idx->first >= list.last()->row_end) {
    return {{nullptr, 0}};
  }
  if (idx->first > te->row_index) {
    TreeElement *parent = te->parent;
    te = idx->rows[idx->first];
    while (te && te->parent != parent) {
      te = te->parent;
    }
  }
  return {{te, idx->end}};
}

/* Equivalent to outliner_scroll_to_active and outliner_scroll_view for a
 * fixed open tree. Opening parents changes row ranks, use Blender for that. */
static bool mixar_scroll(SpaceOutliner *space, ARegion *region, short code)
{
  MixarTree *idx = mixar_slice(space);
  if (!idx || code != ID_OB) {
    return false;
  }
  TreeElement *target = mixar_reveal_target(*idx, idx->active);
  if (!target) {
    return true;
  }
  for (TreeElement *ancestor = target->parent; ancestor; ancestor = ancestor->parent) {
    if (!TSELEM_OPEN(TREESTORE(ancestor), space)) {
      if (space->flag & SO_EXPAND_ON_FOCUS) {
        idx->sliced = false;
        return false;
      }
      target = ancestor;
    }
  }
  View2D &view = region->v2d;
  /* outliner_set_coordinates intentionally excludes OL_Y_OFFSET. */
  const int y = int(view.tot.ymax) - (target->row_index + 1) * UI_UNIT_Y;
  if (!y || !BLI_rctf_isect_y(&view.cur, y)) {
    const int height = int(idx->rows.size()) * UI_UNIT_Y;
    const int ymin = std::min(int(view.cur.ymin), -height);
    const int delta = y + (BLI_rcti_size_y(&view.mask) + 1) / 2 - view.cur.ymax;
    view.cur.ymax += delta;
    view.cur.ymin += delta;
    int offset = 0;
    if (view.cur.ymax > -UI_UNIT_Y) {
      offset = view.cur.ymax;
    }
    else if (view.cur.ymin < ymin) {
      offset = view.cur.ymin - ymin;
    }
    view.cur.ymax -= offset;
    view.cur.ymin -= offset;
  }
  return true;
}

static void mixar_prepare_rows(MixarTree &idx, const View2D &view, int indent)
{
  const int top = int(view.tot.ymax) - UI_UNIT_Y - OL_Y_OFFSET;
  if (idx.sliced && idx.indent == indent && idx.top == top && idx.unit == UI_UNIT_Y &&
      idx.unit_x == UI_UNIT_X)
  {
    /* Offscreen rows retain their indentation but no visible text width. */
    for (int i = idx.first; i < idx.end; ++i) {
      idx.rows[i]->xend = idx.rows[i]->xs;
    }
  }
  else {
    idx.sliced = false;
    idx.rows.clear();
    idx.groups.clear();
    idx.icon_widths.clear();
    idx.unit_x = UI_UNIT_X;
    idx.indent = indent;
    idx.top = top;
    idx.unit = UI_UNIT_Y;
    idx.min_width = 0;
    idx.layout = true;
  }
  idx.first = std::max(0, int((top - view.cur.ymax) / UI_UNIT_Y) - 2);
  idx.end = std::max(0, int((top - view.cur.ymin) / UI_UNIT_Y) + 4);
  if (idx.sliced) {
    idx.end = std::min(idx.end, int(idx.rows.size()));
  }
}

static void mixar_select_layout(SpaceOutliner *space_outliner,
                                ARegion *region,
                                const TreeViewContext &tvc)
{
  if (MixarTree *idx = space_outliner->runtime->index.get()) {
    idx->sliced = idx->selection_redraw && idx->layout && idx->simple && idx->unit == UI_UNIT_Y &&
                  idx->layer == tvc.view_layer && idx->scene == tvc.scene->id.session_uid &&
                  !tvc.ob_edit && !tvc.ob_pose && (region->runtime->do_draw & RGN_DRAW_NO_REBUILD);
    idx->selection_redraw = false;
    if (!(space_outliner->flag & SO_SYNC_SELECT)) {
      idx->synced = false;
    }
  }
}
