/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */


static void outliner_draw_tree_element(ui::Block *block,
                                       const uiFontStyle *fstyle,
                                       const TreeViewContext &tvc,
                                       ARegion *region,
                                       SpaceOutliner *space_outliner,
                                       TreeElement *te,
                                       bool draw_grayed_out,
                                       int startx,
                                       int *starty,
                                       const float restrict_column_width,
                                       TreeElement **te_edit,
                                       int &width)
{
  MixarTree *idx = space_outliner->runtime->index.get();
  if (idx) {
    if (idx->sliced) {
      *starty = idx->top - te->row_index * idx->unit;
    }
    else {
      te->row_index = int(idx->rows.size());
      idx->rows.append(te);
      idx->min_width = std::max(idx->min_width, startx);
    }
  }
  TreeStoreElem *tselem = TREESTORE(te);
  float ufac = UI_UNIT_X / 20.0f;
  int offsx = 0;
  bool merged_objects = false;
  int icon_width = 0;
  eOLDrawState active = OL_DRAWSEL_NONE;
  if (*starty + 2 * UI_UNIT_Y >= region->v2d.cur.ymin && *starty <= region->v2d.cur.ymax) {
    uchar text_color[4];
    ui::theme::get_color_4ubv(TH_TEXT, text_color);
    float icon_bgcolor[4], icon_border[4];
    outliner_icon_background_colors(icon_bgcolor, icon_border);
    const float alpha_fac = element_should_draw_faded(tvc, te, tselem) ? 0.5f : 1.0f;
    int xmax = region->v2d.cur.xmax;

    if ((tselem->flag & TSE_TEXTBUT) && (*te_edit == nullptr)) {
      *te_edit = te;
    }

    /* Icons can be UI buts, we don't want it to overlap with restrict. */
    if (restrict_column_width > 0) {
      xmax -= restrict_column_width + UI_UNIT_X;
    }

    GPU_blend(GPU_BLEND_ALPHA);

    /* Colors for active/selected data. */
    if (tselem->type == TSE_SOME_ID) {
      if (te->idcode == ID_OB) {
        Object *ob = id_cast<Object *>(tselem->id);
        BKE_view_layer_synced_ensure(*tvc.bmain, tvc.scene, tvc.view_layer);
        Base *base = (te->directdata) ? static_cast<Base *>(te->directdata) :
                                        BKE_view_layer_base_find(tvc.view_layer, ob);
        const bool is_selected = (base != nullptr) && ((base->flag & BASE_SELECTED) != 0);

        if (ob == tvc.obact) {
          active = OL_DRAWSEL_ACTIVE;
        }

        if (is_selected) {
          if (ob == tvc.obact) {
            /* Active selected object. */
            ui::theme::get_color_3ubv(TH_ACTIVE_OBJECT, text_color);
            text_color[3] = 255;
          }
          else {
            /* Other selected objects. */
            ui::theme::get_color_3ubv(TH_SELECTED_OBJECT, text_color);
            text_color[3] = 255;
          }
        }
      }
      else if (is_object_data_in_editmode(tselem->id, tvc.obact)) {
        /* Objects being edited. */
        ui::theme::get_color_4fv(TH_EDITED_OBJECT, icon_bgcolor);
        icon_border[3] = 0.3f;
        active = OL_DRAWSEL_ACTIVE;
      }
      else {
        if (tree_element_active_state_get(tvc, te, tselem)) {
          /* Active items like camera or material. */
          icon_bgcolor[3] = 0.2f;
          active = OL_DRAWSEL_ACTIVE;
          if (te->idcode == ID_SCE) {
            ui::theme::get_color_3ubv(TH_TEXT_HI, text_color);
            text_color[3] = 255;
          }
        }
      }
    }
    else {
      active = tree_element_type_active_state_get(tvc, te, tselem);
      if (active != OL_DRAWSEL_NONE) {
        ui::theme::get_color_3ubv(TH_TEXT_HI, text_color);
        text_color[3] = 255;
      }
    }

    /* Active circle. */
    if (active != OL_DRAWSEL_NONE) {
      outliner_draw_active_indicator(float(startx) + offsx + UI_UNIT_X,
                                     float(*starty),
                                     float(startx) + offsx + 2.0f * UI_UNIT_X,
                                     float(*starty) + UI_UNIT_Y,
                                     icon_bgcolor,
                                     icon_border);

      te->flag |= TE_ACTIVE; /* For lookup in display hierarchies. */
    }

    if (tselem->type == TSE_VIEW_COLLECTION_BASE) {
      /* Scene collection in view layer can't expand/collapse. */
    }
    else if (te->subtree.first() || (te->flag & TE_PRETEND_HAS_CHILDREN)) {
      /* Open/close icon, only when sub-levels, except for scene. */
      int icon_x = startx;

      /* Icons a bit higher. */
      if (TSELEM_OPEN(tselem, space_outliner)) {
        ui::icon_draw_alpha(
            float(icon_x) + 2 * ufac, float(*starty) + 1 * ufac, ICON_DOWNARROW_HLT, alpha_fac);
      }
      else {
        ui::icon_draw_alpha(
            float(icon_x) + 2 * ufac, float(*starty) + 1 * ufac, ICON_RIGHTARROW, alpha_fac);
      }
    }
    offsx += UI_UNIT_X;

    /* Data-type icon. */
    if (!ELEM(tselem->type, TSE_RNA_PROPERTY, TSE_RNA_ARRAY_ELEM, TSE_ID_BASE) &&
        tselem_draw_icon(block,
                         xmax,
                         float(startx) + offsx,
                         float(*starty),
                         tselem,
                         te,
                         (tselem->flag & TSE_HIGHLIGHTED_ICON) ? alpha_fac + 0.5f : alpha_fac,
                         true,
                         1))
    {
      offsx += UI_UNIT_X + 4 * ufac;
    }
    else {
      offsx += 2 * ufac;
    }

    const TreeElementRNAStruct *te_rna_struct = tree_element_cast<TreeElementRNAStruct>(te);
    if (ELEM(tselem->type, TSE_SOME_ID, TSE_LAYER_COLLECTION, TSE_LINKED_NODE_TREE) ||
        (te_rna_struct && RNA_struct_is_ID(te_rna_struct->get_pointer_rna().type)))
    {
      const BIFIconID lib_icon = ui::icon_from_library(tselem->id);
      if (lib_icon != ICON_NONE) {
        ui::icon_draw_alpha(
            float(startx) + offsx + 2 * ufac, float(*starty) + 2 * ufac, lib_icon, alpha_fac);
        offsx += UI_UNIT_X + 4 * ufac;
      }

      if ((lib_icon == ICON_NONE) && (GS(tselem->id->name) == ID_IM)) {
        const Image *image = id_cast<Image *>(tselem->id);
        if (BKE_image_has_packedfile(image)) {
          ui::icon_draw_alpha(float(startx) + offsx + 2 * ufac,
                              float(*starty) + 2 * ufac,
                              ICON_PACKAGE,
                              alpha_fac);
          offsx += UI_UNIT_X + 4 * ufac;
        }
      }

      if (tselem->type == TSE_LAYER_COLLECTION) {
        const Collection *collection = id_cast<Collection *>(tselem->id);
        const bool has_importer = collection->importer != nullptr;
        const bool has_exporters = !collection->exporters.is_empty();

        if (has_importer || has_exporters) {
          const int icon_io = (has_importer && has_exporters) ? ICON_IMPORT_EXPORT :
                              (has_importer)                  ? ICON_IMPORT :
                              (has_exporters)                 ? ICON_EXPORT :
                                                                ICON_NONE;

          ui::icon_draw_alpha(
              float(startx) + offsx + 2 * ufac, float(*starty) + 2 * ufac, icon_io, alpha_fac);
          offsx += UI_UNIT_X + 4 * ufac;
        }
      }
    }
    GPU_blend(GPU_BLEND_NONE);

    /* Name. */
    if ((tselem->flag & TSE_TEXTBUT) == 0) {
      if (ELEM(tselem->type, TSE_RNA_PROPERTY, TSE_RNA_ARRAY_ELEM)) {
        ui::theme::get_color_blend_3ubv(TH_BACK, TH_TEXT, 0.75f, text_color);
        text_color[3] = 255;
      }
      text_color[3] *= alpha_fac;
      ui::fontstyle_draw_simple(fstyle, startx + offsx, *starty + 5 * ufac, te->name, text_color);
    }

    offsx += int(UI_UNIT_X + ui::fontstyle_string_width(fstyle, te->name));

    /* Closed item, we draw the icons, not when it's a scene, or master-server list though. */
    if (!TSELEM_OPEN(tselem, space_outliner)) {
      if (te->subtree.first()) {
        if ((tselem->type == TSE_SOME_ID) && (te->idcode == ID_SCE)) {
          /* Pass. */
        }
        /* this tree element always has same amount of branches, so don't draw */
        else if (tselem->type != TSE_R_LAYER) {
          int tempx = startx + offsx;

          GPU_blend(GPU_BLEND_ALPHA);

          merged_objects = mixar_merged_objects(
              idx, te, tvc, block, xmax, &tempx, *starty, alpha_fac, icon_width);
          if (!merged_objects) {
            MergedIconRow merged{};
            outliner_draw_iconrow(block,
                                  fstyle,
                                  tvc,
                                  space_outliner,
                                  &te->subtree,
                                  0,
                                  xmax,
                                  &tempx,
                                  *starty,
                                  alpha_fac,
                                  false,
                                  false,
                                  &merged);
          }

          GPU_blend(GPU_BLEND_NONE);
        }
      }
    }
  }
  /* Store coord and continue, we need coordinates for elements outside view too. */
  te->xs = startx;
  te->ys = *starty;
  te->xend = startx + offsx;
  width = std::max(width, int(te->xend));

  if (TSELEM_OPEN(tselem, space_outliner)) {
    *starty -= UI_UNIT_Y;

    for (TreeElement &ten : mixar_siblings(space_outliner, te->subtree)) {
      if (idx && ten.parent != te) {
        idx->layout = false;
      }
      /* Check if element needs to be drawn grayed out, but also gray out
       * children of a grayed out parent (pass on draw_grayed_out to children). */
      bool draw_children_grayed_out = draw_grayed_out || (ten.flag & TE_DRAGGING);
      outliner_draw_tree_element(block,
                                 fstyle,
                                 tvc,
                                 region,
                                 space_outliner,
                                 &ten,
                                 draw_children_grayed_out,
                                 startx + UI_UNIT_X,
                                 starty,
                                 restrict_column_width,
                                 te_edit,
                                 width);
    }
  }
  else {
    if (idx && idx->sliced && (*starty + 2 * UI_UNIT_Y < region->v2d.cur.ymin ||
                               *starty > region->v2d.cur.ymax)) {
      icon_width = te->icon_width;
    }
    else if (!te->subtree.is_empty() && !merged_objects) {
      outliner_set_subtree_coords(te, icon_width, idx);
    }
    *starty -= UI_UNIT_Y;
  }
  width = std::max(width, icon_width);
  if (idx) {
    if (!idx->sliced) {
      te->row_end = int(idx->rows.size());
    }
    if (!idx->sliced || icon_width != te->icon_width) {
      if (idx->sliced && te->icon_width) {
        auto old = idx->icon_widths.find(te->icon_width);
        BLI_assert(old != idx->icon_widths.end());
        if (old != idx->icon_widths.end()) {
          idx->icon_widths.erase(old);
        }
      }
      te->icon_width = icon_width;
      if (icon_width) {
        idx->icon_widths.insert(icon_width);
      }
    }
  }
}

static bool subtree_contains_object(ListBaseT<TreeElement> *lb)
{
  for (TreeElement &te : *lb) {
    TreeStoreElem *tselem = TREESTORE(&te);
    if ((tselem->type == TSE_SOME_ID) && (te.idcode == ID_OB)) {
      return true;
    }
  }
  return false;
}

static void outliner_draw_hierarchy_line(
    const uint pos, const int x, const int y1, const int y2, const bool draw_dashed)
{
  /* Small vertical padding. */
  const short line_padding = UI_UNIT_Y / 4.0f;

  /* >= is 1.0 for un-dashed lines. */
  immUniform1f("udash_factor", draw_dashed ? 0.5f : 1.0f);

  immBegin(GPU_PRIM_LINES, 2);
  /* Intentionally draw from top to bottom, so collapsing a child item doesn't make the dashes
   * appear to move. */
  immVertex2f(pos, x, y2 + line_padding);
  immVertex2f(pos, x, y1 - line_padding);
  immEnd();
}

static void outliner_draw_hierarchy_lines_recursive(uint pos,
                                                    SpaceOutliner *space_outliner,
                                                    ListBaseT<TreeElement> *lb,
                                                    const TreeViewContext &tvc,
                                                    int startx,
                                                    const uchar col[4],
                                                    bool draw_grayed_out,
                                                    int *starty)
{
  const bTheme *btheme = ui::theme::theme_get();
  int y = *starty;

  /* Draw vertical lines between collections */
  bool draw_hierarchy_line;
  bool use_dashed_line;
  const MixarTree *slice = mixar_slice(space_outliner);
  for (TreeElement &te : mixar_siblings(space_outliner, *lb)) {
    if (slice) {
      *starty = slice->top + (1 - te.row_index) * slice->unit;
    }
    TreeStoreElem *tselem = TREESTORE(&te);
    draw_hierarchy_line = false;
    use_dashed_line = false;
    *starty -= UI_UNIT_Y;
    short color_tag = COLLECTION_COLOR_NONE;

    /* Only draw hierarchy lines for expanded collections and objects with children. */
    if (TSELEM_OPEN(tselem, space_outliner) && !te.subtree.is_empty()) {
      if (tselem->type == TSE_LAYER_COLLECTION) {
        draw_hierarchy_line = true;

        Collection *collection = outliner_collection_from_tree_element(&te);
        color_tag = collection->color_tag;

        y = *starty;
      }
      else if ((tselem->type == TSE_SOME_ID) && (te.idcode == ID_OB)) {
        if (!slice) {
          te.direct_objects = subtree_contains_object(&te.subtree);
        }
        if (te.direct_objects) {
          draw_hierarchy_line = true;
          use_dashed_line = true;
          y = *starty;
        }
      }
      else if (tselem->type == TSE_GREASE_PENCIL_NODE) {
        bke::greasepencil::TreeNode &node =
            tree_element_cast<TreeElementGreasePencilNode>(&te)->node();
        if (node.is_group() && node.as_group().num_direct_nodes() > 0) {
          draw_hierarchy_line = true;
          y = *starty;
        }
      }
      else if (ELEM(tselem->type, TSE_BONE, TSE_EBONE, TSE_POSE_CHANNEL)) {
        draw_hierarchy_line = true;
        use_dashed_line = true;
        y = *starty;
      }

      outliner_draw_hierarchy_lines_recursive(
          pos, space_outliner, &te.subtree, tvc, startx + UI_UNIT_X, col, draw_grayed_out, starty);
    }

    if (slice) {
      *starty = slice->top - (te.row_end - 1) * slice->unit;
    }
    if (draw_hierarchy_line) {
      const short alpha_fac = element_should_draw_faded(tvc, &te, tselem) ? 127 : 255;
      uchar line_color[4];
      if (color_tag != COLLECTION_COLOR_NONE) {
        copy_v4_v4_uchar(line_color, btheme->collection_color[color_tag].color);
      }
      else {
        copy_v4_v4_uchar(line_color, col);
      }

      line_color[3] = alpha_fac;
      immUniformColor4ubv(line_color);
      outliner_draw_hierarchy_line(pos, startx, y, *starty, use_dashed_line);
    }
  }
}

static void outliner_draw_hierarchy_lines(SpaceOutliner *space_outliner,
                                          ListBaseT<TreeElement> *lb,
                                          const TreeViewContext &tvc,
                                          int startx,
                                          int *starty)
{
  GPUVertFormat *format = immVertexFormat();
  uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
  uchar col[4];

  immBindBuiltinProgram(GPU_SHADER_3D_LINE_DASHED_UNIFORM_COLOR);

  float viewport_size[4];
  GPU_viewport_size_get_f(viewport_size);
  immUniform2f("viewport_size", viewport_size[2] / UI_SCALE_FAC, viewport_size[3] / UI_SCALE_FAC);
  immUniform1i("colors_len", 0); /* "simple"  mode */
  immUniform1f("dash_width", 8.0f);
  ui::theme::get_color_blend_3ubv(TH_BACK, TH_TEXT, 0.4f, col);
  col[3] = 255;

  GPU_line_width(1.0f);
  GPU_blend(GPU_BLEND_ALPHA);
  outliner_draw_hierarchy_lines_recursive(
      pos, space_outliner, lb, tvc, startx, col, false, starty);
  GPU_blend(GPU_BLEND_NONE);

  immUnbindProgram();
}

static void outliner_draw_struct_marks(ARegion *region,
                                       SpaceOutliner *space_outliner,
                                       ListBaseT<TreeElement> *lb,
                                       int *starty)
{
  for (TreeElement &te : *lb) {
    TreeStoreElem *tselem = TREESTORE(&te);

    /* Selection status. */
    if (TSELEM_OPEN(tselem, space_outliner)) {
      if (tselem->type == TSE_RNA_STRUCT) {
        GPUVertFormat *format = immVertexFormat();
        uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
        immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
        immThemeColorShadeAlpha(TH_BACK, -15, -200);
        immRectf(pos, 0, *starty + 1, int(region->v2d.cur.xmax), *starty + UI_UNIT_Y - 1);
        immUnbindProgram();
      }
    }

    *starty -= UI_UNIT_Y;
    if (TSELEM_OPEN(tselem, space_outliner)) {
      outliner_draw_struct_marks(region, space_outliner, &te.subtree, starty);
      if (tselem->type == TSE_RNA_STRUCT) {
        GPUVertFormat *format = immVertexFormat();
        uint pos = GPU_vertformat_attr_add(format, "pos", gpu::VertAttrType::SFLOAT_32_32);
        immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
        immThemeColorShadeAlpha(TH_BACK, -15, -200);

        immBegin(GPU_PRIM_LINES, 2);
        immVertex2f(pos, 0, float(*starty) + UI_UNIT_Y);
        immVertex2f(pos, region->v2d.cur.xmax, float(*starty) + UI_UNIT_Y);
        immEnd();

        immUnbindProgram();
      }
    }
  }
}
