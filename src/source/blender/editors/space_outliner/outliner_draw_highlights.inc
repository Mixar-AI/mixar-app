/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */


static void outliner_draw_highlights(const ARegion *region,
                                     const SpaceOutliner *space_outliner,
                                     const float col_selection[4],
                                     const float col_active[4],
                                     const float col_highlight[4],
                                     const float col_searchmatch[4],
                                     int /* start_x */,
                                     int *io_start_y)
{
  const bool is_searching = (SEARCHING_OUTLINER(space_outliner) ||
                             (space_outliner->outlinevis == SO_DATA_API &&
                              space_outliner->search_string[0] != 0));

  const auto open = [&](const TreeElement &te) {
    return !te.subtree.is_empty() && TSELEM_OPEN(TREESTORE(&te), space_outliner);
  };
  const auto paint = [&](const TreeElement *te, const int start_y) {
    const TreeStoreElem *tselem = TREESTORE(te);

    const float ufac = UI_UNIT_X / 20.0f;
    const float radius = UI_UNIT_Y / 8.0f;
    const int padding_x = 3 * UI_SCALE_FAC;
    rctf rect{};
    BLI_rctf_init(&rect,
                  padding_x,
                  int(region->v2d.cur.xmax) - padding_x,
                  start_y + ufac,
                  start_y + UI_UNIT_Y - ufac);
    draw_roundbox_corner_set(ui::CNR_ALL);

    /* Selection status. */
    if ((tselem->flag & TSE_ACTIVE) && (tselem->flag & TSE_SELECTED)) {
      ui::draw_roundbox_4fv(&rect, true, radius, col_active);

      float col_active_outline[4];
      ui::theme::get_color_shade_4fv(TH_SELECT_ACTIVE, 40, col_active_outline);
      ui::draw_roundbox_4fv(&rect, false, radius, col_active_outline);
    }
    else if (tselem->flag & TSE_SELECTED) {
      ui::draw_roundbox_4fv(&rect, true, radius, col_selection);
    }

    /* Highlights. */
    if (tselem->flag & (TSE_DRAG_ANY | TSE_HIGHLIGHTED | TSE_SEARCHMATCH)) {
      if (tselem->flag & TSE_DRAG_ANY) {
        /* Drag and drop highlight. */
        float col_outline[4];
        ui::theme::get_color_blend_4f(TH_TEXT, TH_BACK, 0.4f, col_outline);

        if (tselem->flag & TSE_DRAG_BEFORE) {
          rect.ymax += (1.0f * UI_SCALE_FAC) + (1.0f * U.pixelsize);
          rect.ymin = rect.ymax - (2.0f * U.pixelsize);
          ui::draw_roundbox_4fv(&rect, true, 0.0f, col_outline);
        }
        else if (tselem->flag & TSE_DRAG_AFTER) {
          rect.ymin -= (1.0f * UI_SCALE_FAC) + (1.0f * U.pixelsize);
          rect.ymax = rect.ymin + (2.0f * U.pixelsize);
          ui::draw_roundbox_4fv(&rect, true, 0.0f, col_outline);
        }
        else {
          float col_bg[4];
          ui::theme::get_color_shade_4fv(TH_BACK, 40, col_bg);
          ui::draw_roundbox_4fv_ex(&rect, col_bg, nullptr, 1.0f, col_outline, U.pixelsize, radius);
        }
      }
      else {
        if (is_searching && (tselem->flag & TSE_SEARCHMATCH)) {
          /* Search match highlights. We don't expand items when searching in the data-blocks,
           * but we still want to highlight any filter matches. */
          ui::draw_roundbox_4fv(&rect, true, radius, col_searchmatch);
        }
        else if (tselem->flag & TSE_HIGHLIGHTED) {
          /* Mouse hover highlight. */
          ui::draw_roundbox_4fv(&rect, true, radius, col_highlight);
        }
      }
    }
  };
  const rctf &visible = region->v2d.cur;
  if (const MixarTree *idx = mixar_slice(space_outliner)) {
    for (int i = idx->first; i < idx->end; ++i) {
      paint(idx->rows[i], idx->top - i * idx->unit);
    }
    return;
  }
  mixar_highlight_rows(space_outliner->runtime->tree,
                       *io_start_y,
                       UI_UNIT_Y,
                       visible.ymin,
                       visible.ymax,
                       open,
                       paint);
}

static void outliner_draw_highlights(ARegion *region,
                                     SpaceOutliner *space_outliner,
                                     int startx,
                                     int *starty)
{
  const float col_highlight[4] = {1.0f, 1.0f, 1.0f, 0.13f};
  float col_selection[4], col_active[4], col_searchmatch[4];

  ui::theme::get_color_3fv(TH_SELECT_HIGHLIGHT, col_selection);
  col_selection[3] = 1.0f; /* No alpha. */
  ui::theme::get_color_3fv(TH_SELECT_ACTIVE, col_active);
  col_active[3] = 1.0f; /* No alpha. */
  ui::theme::get_color_4fv(TH_MATCH, col_searchmatch);
  col_searchmatch[3] = 0.5f;

  GPU_blend(GPU_BLEND_ALPHA);
  outliner_draw_highlights(region,
                           space_outliner,
                           col_selection,
                           col_active,
                           col_highlight,
                           col_searchmatch,
                           startx,
                           starty);
  GPU_blend(GPU_BLEND_NONE);
}

static void outliner_draw_tree(ui::Block *block,
                               const TreeViewContext &tvc,
                               ARegion *region,
                               SpaceOutliner *space_outliner,
                               const float right_column_width,
                               const bool use_mode_column,
                               const bool use_warning_column,
                               TreeElement **te_edit,
                               int &width,
                               int &height)
{
  const uiFontStyle *fstyle = UI_FSTYLE_WIDGET;

  short columns_offset = use_mode_column ? UI_UNIT_X : 0;

  /* Move the tree a unit left in view layer mode */
  if ((space_outliner->outlinevis == SO_VIEW_LAYER) &&
      !(space_outliner->filter & SO_FILTER_NO_COLLECTION) &&
      (space_outliner->filter & SO_FILTER_NO_VIEW_LAYERS))
  {
    columns_offset -= UI_UNIT_X;
  }

  if (use_warning_column) {
    columns_offset += UI_UNIT_X;
  }

  MixarTree *idx = space_outliner->runtime->index.get();
  if (idx) {
    idx->sliced &= idx->icon_layer == tvc.layer_collection;
    idx->icon_layer = tvc.layer_collection;
    mixar_prepare_rows(*idx, region->v2d, columns_offset);
  }
  GPU_blend(GPU_BLEND_ALPHA); /* Only once. */

  if (space_outliner->outlinevis == SO_DATA_API) {
    /* struct marks */
    int starty = int(region->v2d.tot.ymax) - UI_UNIT_Y - OL_Y_OFFSET;
    outliner_draw_struct_marks(region, space_outliner, &space_outliner->runtime->tree, &starty);
  }

  /* Draw highlights before hierarchy. */
  int scissor[4] = {0};
  {
    int starty = int(region->v2d.tot.ymax) - UI_UNIT_Y - OL_Y_OFFSET;
    int startx = 0;
    outliner_draw_highlights(region, space_outliner, startx, &starty);

    /* Set scissor so tree elements or lines can't overlap restriction icons. */
    if (right_column_width > 0.0f) {
      int mask_x = BLI_rcti_size_x(&region->v2d.mask) - int(right_column_width) + 1;
      CLAMP_MIN(mask_x, 0);

      GPU_scissor_get(scissor);
      GPU_scissor(0, 0, mask_x, region->winy);
    }
  }

  /* Draw hierarchy lines for collections and object children. */
  {
    int starty = int(region->v2d.tot.ymax) - OL_Y_OFFSET;
    int startx = columns_offset + UI_UNIT_X / 2 - (U.pixelsize + 1) / 2;
    outliner_draw_hierarchy_lines(
        space_outliner, &space_outliner->runtime->tree, tvc, startx, &starty);
  }

  /* Items themselves. */
  {
    int starty = int(region->v2d.tot.ymax) - UI_UNIT_Y - OL_Y_OFFSET;
    const int first_y = starty;
    int startx = columns_offset;
    for (TreeElement &te : mixar_siblings(space_outliner, space_outliner->runtime->tree)) {
      if (idx && te.parent) {
        idx->layout = false;
      }
      outliner_draw_tree_element(block,
                                 fstyle,
                                 tvc,
                                 region,
                                 space_outliner,
                                 &te,
                                 (te.flag & TE_DRAGGING) != 0,
                                 startx,
                                 &starty,
                                 right_column_width,
                                 te_edit,
                                 width);
    }
    height = first_y - starty;
    if (idx) {
      idx->end = std::min(idx->end, int(idx->rows.size()));
      height = int(idx->rows.size()) * UI_UNIT_Y;
      width = std::max(width, idx->min_width);
      if (!idx->icon_widths.empty()) {
        width = std::max(width, *idx->icon_widths.rbegin());
      }
    }

    if (right_column_width > 0.0f) {
      /* Reset scissor. */
      GPU_scissor(UNPACK4(scissor));
    }
  }
}

static void outliner_back(ARegion *region)
{
  int ystart;

  ystart = int(region->v2d.tot.ymax);
  ystart = UI_UNIT_Y * (ystart / (UI_UNIT_Y)) - OL_Y_OFFSET;

  GPUVertFormat *format = immVertexFormat();
  uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);

  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);

  float col_alternating[4];
  ui::theme::get_color_4fv(TH_ROW_ALTERNATE, col_alternating);
  immUniformThemeColorBlend(TH_BACK, TH_ROW_ALTERNATE, col_alternating[3]);

  const float x1 = 0.0f, x2 = region->v2d.cur.xmax;
  float y1 = ystart, y2;
  int tot = int(floor(ystart - region->v2d.cur.ymin + 2 * UI_UNIT_Y)) / (2 * UI_UNIT_Y);

  /* Keep alternating stripes anchored at the same even row. */
  const int skip = std::max(0, int((ystart - region->v2d.cur.ymax) / (2 * UI_UNIT_Y)) - 1);
  tot -= skip;
  y1 -= skip * 2 * UI_UNIT_Y;
  if (tot > 0) {
    immBegin(GPU_PRIM_TRIS, 6 * tot);
    while (tot--) {
      y1 -= 2 * UI_UNIT_Y;
      y2 = y1 + UI_UNIT_Y;
      immVertex2f(pos, x1, y1);
      immVertex2f(pos, x2, y1);
      immVertex2f(pos, x2, y2);

      immVertex2f(pos, x1, y1);
      immVertex2f(pos, x2, y2);
      immVertex2f(pos, x1, y2);
    }
    immEnd();
  }
  immUnbindProgram();
}

static int outliner_data_api_buttons_start_x(int max_tree_width)
{
  return max_ii(OL_RNA_COLX, max_tree_width + OL_RNA_COL_SPACEX);
}

static int outliner_width(SpaceOutliner *space_outliner,
                          int max_tree_width,
                          float right_column_width)
{
  if (space_outliner->outlinevis == SO_DATA_API) {
    return outliner_data_api_buttons_start_x(max_tree_width) + OL_RNA_COL_SIZEX +
           10 * UI_SCALE_FAC;
  }
  return max_tree_width + right_column_width;
}

static void outliner_update_viewable_area(ARegion *region,
                                          SpaceOutliner *space_outliner,
                                          int tree_width,
                                          int tree_height,
                                          float right_column_width)
{
  int sizex = outliner_width(space_outliner, tree_width, right_column_width);
  int sizey = tree_height;

  /* Extend size to allow for horizontal scroll-bar and extra offset. */
  sizey += V2D_SCROLL_HEIGHT + OL_Y_OFFSET;

  ui::view2d_totRect_set(&region->v2d, sizex, sizey);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Main Entry-point
 *
 * Draw contents of Outliner editor.
 * \{ */

void draw_outliner(const bContext *C, bool do_rebuild)
{
  Main *mainvar = CTX_data_main(C);
  WorkSpace *workspace = CTX_wm_workspace(C);
  ARegion *region = CTX_wm_region(C);
  View2D *v2d = &region->v2d;
  SpaceOutliner *space_outliner = CTX_wm_space_outliner(C);
  ui::Block *block;
  TreeElement *te_edit = nullptr;

  TreeViewContext tvc;
  outliner_viewcontext_init(C, &tvc);

  /* FIXME(@ideasman42): There is an order of initialization problem here between
   * `v2d->cur` & `v2d->tot` where this function reads from `v2d->cur` for the scroll position
   * but may reset the scroll position *without* drawing into the clamped position.
   *
   * The `on_scroll` argument is used for an optional second draw pass.
   *
   * See `USE_OUTLINER_DRAW_CLAMPS_SCROLL_HACK` & #128346 for a full description. */

  if (do_rebuild) {
    {
      Mixar_StallScope scope("outliner", "build");
      outliner_build_tree(mainvar, workspace, tvc.scene, tvc.view_layer, space_outliner, region);
    }

    mixar_select_layout(space_outliner, region, tvc);
    /* If global sync select is dirty, flag other outliners. */
    if (ED_outliner_select_sync_is_dirty(C)) {
      ED_outliner_select_sync_flag_outliners(C);
    }

    /* Sync selection state from view layer. */
    if (space_outliner->flag & SO_SYNC_SELECT) {
      if (!ELEM(space_outliner->outlinevis,
                SO_LIBRARIES,
                SO_OVERRIDES_LIBRARY,
                SO_DATA_API,
                SO_ID_ORPHANS))
      {
        short idcode = 0;
        Mixar_StallScope scope("outliner", "sync_and_scroll");
        if (outliner_sync_selection(C, tvc, space_outliner, idcode) &&
            (space_outliner->flag & SO_SCROLL_TO_ACTIVE))
        {
          if (!mixar_scroll(space_outliner, region, idcode)) {
            outliner_scroll_to_active(space_outliner, region, idcode);
          }
        }
      }
    }
  }

  /* Force display to pixel coords. */
  v2d->flag |= (V2D_PIXELOFS_X | V2D_PIXELOFS_Y);
  /* Set matrix for 2D-view controls. */
  ui::view2d_view_ortho(v2d);

  /* Only show mode column in View Layers and Scenes view. */
  const bool use_mode_column = outliner_shows_mode_column(*space_outliner);
  /* The only warning providers are Library IDs and the override display.
   * A local-only View Layer tree contains neither. */
  const bool local_view_layer = space_outliner->outlinevis == SO_VIEW_LAYER &&
                                (mainvar->libraries.is_empty() ||
                                 (space_outliner->runtime->index &&
                                  !space_outliner->runtime->index->library_rows));
  const bool use_warning_column = !local_view_layer && outliner_has_element_warnings(*space_outliner);

  /* Draw outliner stuff (background, hierarchy lines and names). */
  const float right_column_width = outliner_right_columns_width(space_outliner);
  outliner_back(region);
  block = block_begin(C, region, __func__, ui::EmbossType::Emboss);
  /* Accumulate the same dimensions as outliner_tree_dimensions while
   * setting row coordinates, including the extents of collapsed icons. */
  int tree_width = 0, tree_height = 0;
  outliner_draw_tree(block,
                     tvc,
                     region,
                     space_outliner,
                     right_column_width,
                     use_mode_column,
                     use_warning_column,
                     &te_edit,
                     tree_width,
                     tree_height);

  /* Default to no emboss for outliner UI. */
  block_emboss_set(block, ui::EmbossType::NoneOrStatus);

  if (space_outliner->outlinevis == SO_DATA_API) {
    int buttons_start_x = outliner_data_api_buttons_start_x(tree_width);
    /* draw rna buttons */
    outliner_draw_separator(region, buttons_start_x);
    outliner_draw_separator(region, buttons_start_x + OL_RNA_COL_SIZEX);

    block_emboss_set(block, ui::EmbossType::Emboss);
    outliner_draw_rnabuts(block, region, space_outliner, buttons_start_x);
    block_emboss_set(block, ui::EmbossType::NoneOrStatus);
  }
  else if (ELEM(space_outliner->outlinevis, SO_ID_ORPHANS, SO_LIBRARIES)) {
    outliner_draw_userbuts(block, region, space_outliner);
  }
  else if (space_outliner->outlinevis == SO_OVERRIDES_LIBRARY) {
    const int x = region->v2d.cur.xmax - right_column_width;
    outliner_draw_separator(region, x);
    if (space_outliner->lib_override_view_mode == SO_LIB_OVERRIDE_VIEW_PROPERTIES) {
      block_emboss_set(block, ui::EmbossType::Emboss);
      block_flag_enable(block, ui::BLOCK_NO_DRAW_OVERRIDDEN_STATE);
      outliner_draw_overrides_rna_buts(
          block, region, space_outliner, &space_outliner->runtime->tree, x);
      block_emboss_set(block, ui::EmbossType::NoneOrStatus);
    }
    else if (space_outliner->lib_override_view_mode == SO_LIB_OVERRIDE_VIEW_HIERARCHIES) {
      outliner_draw_overrides_restrictbuts(
          mainvar, block, region, space_outliner, &space_outliner->runtime->tree, x);
    }
  }
  else if (right_column_width > 0.0f) {
    /* draw restriction columns */
    RestrictPropertiesActive props_active;
    memset(&props_active, 1, sizeof(RestrictPropertiesActive));
    outliner_draw_restrictbuts(block,
                               *tvc.bmain,
                               tvc.scene,
                               tvc.view_layer,
                               region,
                               space_outliner,
                               &space_outliner->runtime->tree,
                               props_active);

    /* For View Layer and Scenes, draw the optional users column as the rightmost column. */
    if (ELEM(space_outliner->outlinevis, SO_VIEW_LAYER, SO_SCENES) &&
        (space_outliner->flag & SO_USERS_COLUMN))
    {
      outliner_draw_userbuts(block, region, space_outliner);
    }
  }

  /* Draw mode icons */
  if (use_mode_column) {
    outliner_draw_mode_column(block, region, tvc, space_outliner);
  }

  /* Draw warning icons */
  if (use_warning_column) {
    outliner_draw_warning_column(block, region, space_outliner, use_mode_column);
  }

  block_emboss_set(block, ui::EmbossType::Emboss);

  /* Draw edit buttons if necessary. */
  if (te_edit) {
    outliner_buttons(C, block, region, right_column_width, te_edit);
  }

  block_end(C, block);
  block_draw(C, block);

  /* Update total viewable region. */
  outliner_update_viewable_area(
      region, space_outliner, tree_width, tree_height, right_column_width);
}

/** \} */

}  // namespace ed::outliner

int ED_outliner_icon_from_id(const ID &id)
{
  return ed::outliner::tree_element_get_icon_from_id(&id);
}

bool ED_outliner_support_searching(const SpaceOutliner *space_outliner)
{
  return !((space_outliner->outlinevis == SO_OVERRIDES_LIBRARY) &&
           (space_outliner->lib_override_view_mode == SO_LIB_OVERRIDE_VIEW_HIERARCHIES));
}

}  // namespace blender
