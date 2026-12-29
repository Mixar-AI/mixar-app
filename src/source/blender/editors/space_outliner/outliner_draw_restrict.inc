/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

static void outliner_draw_restrictbuts(ui::Block *block,
                                       const Main &bmain,
                                       Scene *scene,
                                       ViewLayer *view_layer,
                                       ARegion *region,
                                       SpaceOutliner *space_outliner,
                                       ListBaseT<TreeElement> *lb,
                                       RestrictPropertiesActive props_active_parent)
{
  /* Get RNA properties (once for speed). */
  static RestrictProperties props = {false};
  if (!props.initialized) {
    props.object_hide_viewport = RNA_struct_type_find_property(RNA_Object, "hide_viewport");
    props.object_hide_select = RNA_struct_type_find_property(RNA_Object, "hide_select");
    props.object_hide_render = RNA_struct_type_find_property(RNA_Object, "hide_render");
    props.object_holdout = RNA_struct_type_find_property(RNA_Object, "is_holdout");
    props.object_indirect_only = RNA_struct_type_find_property(RNA_Object, "visible_camera");
    props.base_hide_viewport = RNA_struct_type_find_property(RNA_ObjectBase, "hide_viewport");
    props.collection_hide_viewport = RNA_struct_type_find_property(RNA_Collection,
                                                                   "hide_viewport");
    props.collection_hide_select = RNA_struct_type_find_property(RNA_Collection, "hide_select");
    props.collection_hide_render = RNA_struct_type_find_property(RNA_Collection, "hide_render");
    props.layer_collection_exclude = RNA_struct_type_find_property(RNA_LayerCollection, "exclude");
    props.layer_collection_holdout = RNA_struct_type_find_property(RNA_LayerCollection, "holdout");
    props.layer_collection_indirect_only = RNA_struct_type_find_property(RNA_LayerCollection,
                                                                         "indirect_only");
    props.layer_collection_hide_viewport = RNA_struct_type_find_property(RNA_LayerCollection,
                                                                         "hide_viewport");
    props.modifier_show_viewport = RNA_struct_type_find_property(RNA_Modifier, "show_viewport");
    props.modifier_show_render = RNA_struct_type_find_property(RNA_Modifier, "show_render");

    props.constraint_enable = RNA_struct_type_find_property(RNA_Constraint, "enabled");

    props.bone_hide_viewport = RNA_struct_type_find_property(RNA_PoseBone, "hide");

    props.initialized = true;
  }

  struct {
    int enable;
    int select;
    int hide;
    int viewport;
    int render;
    int indirect_only;
    int holdout;
  } restrict_offsets = {0};
  int restrict_column_offset = 0;

  /* This will determine the order of drawing from RIGHT to LEFT. */
  if (ELEM(space_outliner->outlinevis, SO_VIEW_LAYER, SO_SCENES)) {
    /* Users column is the rightmost in both View Layer and Scenes; reserve its slot. */
    if (space_outliner->flag & SO_USERS_COLUMN) {
      restrict_column_offset++;
    }
  }
  if (space_outliner->outlinevis == SO_VIEW_LAYER) {
    if (space_outliner->show_restrict_flags & SO_RESTRICT_INDIRECT_ONLY) {
      restrict_offsets.indirect_only = (++restrict_column_offset) * UI_UNIT_X + V2D_SCROLL_WIDTH;
    }
    if (space_outliner->show_restrict_flags & SO_RESTRICT_HOLDOUT) {
      restrict_offsets.holdout = (++restrict_column_offset) * UI_UNIT_X + V2D_SCROLL_WIDTH;
    }
  }
  if (space_outliner->show_restrict_flags & SO_RESTRICT_RENDER) {
    restrict_offsets.render = (++restrict_column_offset) * UI_UNIT_X + V2D_SCROLL_WIDTH;
  }
  if (space_outliner->show_restrict_flags & SO_RESTRICT_VIEWPORT) {
    restrict_offsets.viewport = (++restrict_column_offset) * UI_UNIT_X + V2D_SCROLL_WIDTH;
  }
  if (space_outliner->show_restrict_flags & SO_RESTRICT_HIDE) {
    restrict_offsets.hide = (++restrict_column_offset) * UI_UNIT_X + V2D_SCROLL_WIDTH;
  }
  if (space_outliner->show_restrict_flags & SO_RESTRICT_SELECT) {
    restrict_offsets.select = (++restrict_column_offset) * UI_UNIT_X + V2D_SCROLL_WIDTH;
  }
  if (space_outliner->outlinevis == SO_VIEW_LAYER &&
      space_outliner->show_restrict_flags & SO_RESTRICT_ENABLE)
  {
    restrict_offsets.enable = (++restrict_column_offset) * UI_UNIT_X + V2D_SCROLL_WIDTH;
  }

  BLI_assert((restrict_column_offset * UI_UNIT_X + V2D_SCROLL_WIDTH) ==
             outliner_right_columns_width(space_outliner));

  /* Create buttons. */
  ui::Button *bt;

  for (TreeElement &te : mixar_siblings(space_outliner, *lb)) {
    /* Coordinates were set by outliner_draw_tree_element this pass.
     * Later siblings and descendants are all lower. */
    if (te.ys + 2 * UI_UNIT_Y < region->v2d.cur.ymin) {
      break;
    }
    TreeStoreElem *tselem = TREESTORE(&te);
    RestrictPropertiesActive props_active = props_active_parent;

    if (te.ys + 2 * UI_UNIT_Y >= region->v2d.cur.ymin && te.ys <= region->v2d.cur.ymax) {
      if (tselem->type == TSE_R_LAYER &&
          ELEM(space_outliner->outlinevis, SO_SCENES, SO_VIEW_LAYER))
      {
        if (space_outliner->show_restrict_flags & SO_RESTRICT_RENDER) {
          /* View layer render toggle. */
          ViewLayer *layer = static_cast<ViewLayer *>(te.directdata);

          bt = uiDefIconButBit(block,
                               ui::ButtonType::IconToggleN,
                               VIEW_LAYER_RENDER,
                               ICON_RESTRICT_RENDER_OFF,
                               int(region->v2d.cur.xmax - restrict_offsets.render),
                               te.ys,
                               UI_UNIT_X,
                               UI_UNIT_Y,
                               &layer->flag,
                               0,
                               0,
                               TIP_("Use view layer for rendering"));
          button_func_set(bt, restrictbutton_r_lay_fn, tselem->id, nullptr);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          button_drawflag_enable(bt, ui::BUT_ICON_REVERSE);
        }
      }
      else if (((tselem->type == TSE_SOME_ID) && (te.idcode == ID_OB)) &&
               (te.flag & TE_CHILD_NOT_IN_COLLECTION))
      {
        /* Don't show restrict columns for children that are not directly inside the collection. */
      }
      else if ((tselem->type == TSE_SOME_ID) && (te.idcode == ID_OB)) {
        Object *ob = id_cast<Object *>(tselem->id);
        PointerRNA ptr = RNA_id_pointer_create(&ob->id);

        if (space_outliner->show_restrict_flags & SO_RESTRICT_HIDE) {
          BKE_view_layer_synced_ensure(bmain, scene, view_layer);
          Base *base = (te.directdata) ? static_cast<Base *>(te.directdata) :
                                         BKE_view_layer_base_find(view_layer, ob);
          if (base) {
            PointerRNA base_ptr = RNA_pointer_create_discrete(&scene->id, RNA_ObjectBase, base);
            bt = uiDefIconButR_prop(block,
                                    ui::ButtonType::IconToggle,
                                    ICON_NONE,
                                    int(region->v2d.cur.xmax - restrict_offsets.hide),
                                    te.ys,
                                    UI_UNIT_X,
                                    UI_UNIT_Y,
                                    &base_ptr,
                                    props.base_hide_viewport,
                                    -1,
                                    0,
                                    0,
                                    TIP_("Temporarily hide in viewport\n"
                                         " \u2022 Shift to set children"));
            button_func_set(
                bt, outliner__base_set_flag_recursive_fn, base, (void *)"hide_viewport");
            button_flag_enable(bt, ui::BUT_DRAG_LOCK);
            if (!props_active.base_hide_viewport) {
              button_flag_enable(bt, ui::BUT_INACTIVE);
            }
          }
        }

        if (space_outliner->show_restrict_flags & SO_RESTRICT_SELECT) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  ICON_NONE,
                                  int(region->v2d.cur.xmax - restrict_offsets.select),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  props.object_hide_select,
                                  -1,
                                  0,
                                  0,
                                  TIP_("Disable selection in viewport\n"
                                       " \u2022 Shift to set children"));
          button_func_set(
              bt, outliner__object_set_flag_recursive_fn, ob, const_cast<char *>("hide_select"));
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          if (!props_active.object_hide_select) {
            button_flag_enable(bt, ui::BUT_INACTIVE);
          }
        }

        if (space_outliner->show_restrict_flags & SO_RESTRICT_VIEWPORT) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  ICON_NONE,
                                  int(region->v2d.cur.xmax - restrict_offsets.viewport),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  props.object_hide_viewport,
                                  -1,
                                  0,
                                  0,
                                  TIP_("Globally disable in viewports\n"
                                       " \u2022 Shift to set children"));
          button_func_set(bt, outliner__object_set_flag_recursive_fn, ob, (void *)"hide_viewport");
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          if (!props_active.object_hide_viewport) {
            button_flag_enable(bt, ui::BUT_INACTIVE);
          }
        }

        if (space_outliner->show_restrict_flags & SO_RESTRICT_RENDER) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  ICON_NONE,
                                  int(region->v2d.cur.xmax - restrict_offsets.render),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  props.object_hide_render,
                                  -1,
                                  0,
                                  0,
                                  TIP_("Globally disable in renders\n"
                                       " \u2022 Shift to set children"));
          button_func_set(
              bt, outliner__object_set_flag_recursive_fn, ob, const_cast<char *>("hide_render"));
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          if (!props_active.object_hide_render) {
            button_flag_enable(bt, ui::BUT_INACTIVE);
          }
        }

        if (space_outliner->outlinevis == SO_VIEW_LAYER) {
          if (space_outliner->show_restrict_flags & SO_RESTRICT_HOLDOUT) {
            bt = uiDefIconButR_prop(block,
                                    ui::ButtonType::IconToggle,
                                    ICON_NONE,
                                    int(region->v2d.cur.xmax - restrict_offsets.holdout),
                                    te.ys,
                                    UI_UNIT_X,
                                    UI_UNIT_Y,
                                    &ptr,
                                    props.object_holdout,
                                    -1,
                                    0,
                                    0,
                                    TIP_("Render object as holdout\n"
                                         " \u2022 Shift to set children"));
            button_func_set(
                bt, outliner__object_set_flag_recursive_fn, ob, const_cast<char *>("is_holdout"));
            button_flag_enable(bt, ui::BUT_DRAG_LOCK);
            if (!props_active.object_holdout) {
              button_flag_enable(bt, ui::BUT_INACTIVE);
            }
          }
          if (space_outliner->show_restrict_flags & SO_RESTRICT_INDIRECT_ONLY) {
            if (OB_TYPE_IS_GEOMETRY(ob->type) && ob->type != OB_GREASE_PENCIL) {
              bt = uiDefIconButR_prop(block,
                                      ui::ButtonType::IconToggleN,
                                      ICON_NONE,
                                      int(region->v2d.cur.xmax - restrict_offsets.indirect_only),
                                      te.ys,
                                      UI_UNIT_X,
                                      UI_UNIT_Y,
                                      &ptr,
                                      props.object_indirect_only,
                                      -1,
                                      0,
                                      0,
                                      TIP_("Object will contribute indirectly as shadows\n"
                                           " \u2022 Shift to set children"));
              button_func_set(bt,
                              outliner__object_set_flag_recursive_fn,
                              ob,
                              const_cast<char *>("visible_camera"));
              button_flag_enable(bt, ui::BUT_DRAG_LOCK);
              if (!props_active.object_indirect_only ||
                  RNA_property_boolean_get(&ptr, props.object_holdout))
              {
                button_flag_enable(bt, ui::BUT_INACTIVE);
              }
            }
          }
        }
      }
      else if (tselem->type == TSE_CONSTRAINT) {
        bConstraint *con = static_cast<bConstraint *>(te.directdata);

        PointerRNA ptr = RNA_pointer_create_discrete(tselem->id, RNA_Constraint, con);

        if (space_outliner->show_restrict_flags & SO_RESTRICT_HIDE) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  ICON_NONE,
                                  int(region->v2d.cur.xmax - restrict_offsets.hide),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  props.constraint_enable,
                                  -1,
                                  0,
                                  0,
                                  nullptr);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          if (!props_active.constraint_enable) {
            button_flag_enable(bt, ui::BUT_INACTIVE);
          }
        }
      }
      else if (tselem->type == TSE_MODIFIER) {
        ModifierData *md = static_cast<ModifierData *>(te.directdata);

        PointerRNA ptr = RNA_pointer_create_discrete(tselem->id, RNA_Modifier, md);

        if (space_outliner->show_restrict_flags & SO_RESTRICT_VIEWPORT) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  ICON_NONE,
                                  int(region->v2d.cur.xmax - restrict_offsets.viewport),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  props.modifier_show_viewport,
                                  -1,
                                  0,
                                  0,
                                  std::nullopt);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          if (!props_active.modifier_show_viewport) {
            button_flag_enable(bt, ui::BUT_INACTIVE);
          }
        }

        if (space_outliner->show_restrict_flags & SO_RESTRICT_RENDER) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  ICON_NONE,
                                  int(region->v2d.cur.xmax - restrict_offsets.render),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  props.modifier_show_render,
                                  -1,
                                  0,
                                  0,
                                  std::nullopt);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          if (!props_active.modifier_show_render) {
            button_flag_enable(bt, ui::BUT_INACTIVE);
          }
        }
      }
      else if (tselem->type == TSE_POSE_CHANNEL) {
        bPoseChannel *pchan = static_cast<bPoseChannel *>(te.directdata);
        Object *ob = id_cast<Object *>(tselem->id);
        bArmature *arm = id_cast<bArmature *>(ob->data);

        PointerRNA ptr = RNA_pointer_create_discrete(&arm->id, RNA_PoseBone, pchan);

        if (space_outliner->show_restrict_flags & SO_RESTRICT_VIEWPORT) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  ICON_NONE,
                                  int(region->v2d.cur.xmax - restrict_offsets.viewport),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  props.bone_hide_viewport,
                                  -1,
                                  0,
                                  0,
                                  TIP_("Restrict visibility in the 3D View\n"
                                       " \u2022 Shift to set children"));
          button_func_set(bt, restrictbutton_bone_visibility_fn, ob, pchan);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          button_drawflag_enable(bt, ui::BUT_ICON_REVERSE);
        }
