/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */


        if (space_outliner->show_restrict_flags & SO_RESTRICT_SELECT) {
          Bone *bone = pchan->bone_get(*ob);
          bt = uiDefIconButBit(block,
                               ui::ButtonType::IconToggle,
                               BONE_UNSELECTABLE,
                               ICON_RESTRICT_SELECT_OFF,
                               int(region->v2d.cur.xmax - restrict_offsets.select),
                               te.ys,
                               UI_UNIT_X,
                               UI_UNIT_Y,
                               &bone->flag,
                               0,
                               0,
                               TIP_("Restrict selection in the 3D View\n"
                                    " \u2022 Shift to set children"));
          button_func_set(bt, restrictbutton_bone_select_fn, ob->data, bone);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          button_drawflag_enable(bt, ui::BUT_ICON_REVERSE);
        }
      }
      else if (tselem->type == TSE_EBONE) {
        bArmature *arm = id_cast<bArmature *>(tselem->id);
        EditBone *ebone = static_cast<EditBone *>(te.directdata);

        if (space_outliner->show_restrict_flags & SO_RESTRICT_VIEWPORT) {
          bt = uiDefIconButBit(block,
                               ui::ButtonType::IconToggle,
                               BONE_HIDDEN_A,
                               ICON_RESTRICT_VIEW_OFF,
                               int(region->v2d.cur.xmax - restrict_offsets.viewport),
                               te.ys,
                               UI_UNIT_X,
                               UI_UNIT_Y,
                               &ebone->flag,
                               0,
                               0,
                               TIP_("Restrict visibility in the 3D View\n"
                                    " \u2022 Shift to set children"));
          button_func_set(bt, restrictbutton_ebone_visibility_fn, arm, ebone);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          button_drawflag_enable(bt, ui::BUT_ICON_REVERSE);
        }

        if (space_outliner->show_restrict_flags & SO_RESTRICT_SELECT) {
          bt = uiDefIconButBit(block,
                               ui::ButtonType::IconToggle,
                               BONE_UNSELECTABLE,
                               ICON_RESTRICT_SELECT_OFF,
                               int(region->v2d.cur.xmax - restrict_offsets.select),
                               te.ys,
                               UI_UNIT_X,
                               UI_UNIT_Y,
                               &ebone->flag,
                               0,
                               0,
                               TIP_("Restrict selection in the 3D View\n"
                                    " \u2022 Shift to set children"));
          button_func_set(bt, restrictbutton_ebone_select_fn, arm, ebone);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          button_drawflag_enable(bt, ui::BUT_ICON_REVERSE);
        }
      }
      else if (tselem->type == TSE_GP_LAYER) {
        ID *id = tselem->id;
        bGPDlayer *gpl = static_cast<bGPDlayer *>(te.directdata);

        if (space_outliner->show_restrict_flags & SO_RESTRICT_HIDE) {
          bt = uiDefIconButBit(block,
                               ui::ButtonType::IconToggle,
                               GP_LAYER_HIDE,
                               ICON_HIDE_OFF,
                               int(region->v2d.cur.xmax - restrict_offsets.hide),
                               te.ys,
                               UI_UNIT_X,
                               UI_UNIT_Y,
                               &gpl->flag,
                               0,
                               0,
                               TIP_("Restrict visibility in the 3D View"));
          button_func_set(bt, restrictbutton_gp_layer_flag_fn, id, gpl);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          button_drawflag_enable(bt, ui::BUT_ICON_REVERSE);
        }

        if (space_outliner->show_restrict_flags & SO_RESTRICT_SELECT) {
          bt = uiDefIconButBit(block,
                               ui::ButtonType::IconToggle,
                               GP_LAYER_LOCKED,
                               ICON_UNLOCKED,
                               int(region->v2d.cur.xmax - restrict_offsets.select),
                               te.ys,
                               UI_UNIT_X,
                               UI_UNIT_Y,
                               &gpl->flag,
                               0,
                               0,
                               TIP_("Restrict editing of strokes and keyframes in this layer"));
          button_func_set(bt, restrictbutton_gp_layer_flag_fn, id, gpl);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
        }
      }
      else if (tselem->type == TSE_GREASE_PENCIL_NODE) {
        bke::greasepencil::TreeNode &node =
            tree_element_cast<TreeElementGreasePencilNode>(&te)->node();
        PointerRNA ptr;
        PropertyRNA *hide_prop;
        if (node.is_layer()) {
          ptr = RNA_pointer_create_discrete(tselem->id, RNA_GreasePencilLayer, &node);
          hide_prop = RNA_struct_type_find_property(RNA_GreasePencilLayer, "hide");
        }
        else if (node.is_group()) {
          ptr = RNA_pointer_create_discrete(tselem->id, RNA_GreasePencilLayerGroup, &node);
          hide_prop = RNA_struct_type_find_property(RNA_GreasePencilLayerGroup, "hide");
        }

        if (space_outliner->show_restrict_flags & SO_RESTRICT_HIDE) {
          bt = uiDefIconButR_prop(block,
                                  ui::ButtonType::IconToggle,
                                  0,
                                  int(region->v2d.cur.xmax - restrict_offsets.hide),
                                  te.ys,
                                  UI_UNIT_X,
                                  UI_UNIT_Y,
                                  &ptr,
                                  hide_prop,
                                  -1,
                                  0,
                                  0,
                                  std::nullopt);
          button_flag_enable(bt, ui::BUT_DRAG_LOCK);
          if (node.parent_group() && !node.parent_group()->is_visible()) {
            button_flag_enable(bt, ui::BUT_INACTIVE);
          }
        }
      }
      else if (outliner_is_collection_tree_element(&te)) {
        PointerRNA collection_ptr;
        PointerRNA layer_collection_ptr;

        if (outliner_restrict_properties_collection_set(
                scene, &te, &collection_ptr, &layer_collection_ptr, &props, &props_active))
        {

          LayerCollection *layer_collection = (tselem->type == TSE_LAYER_COLLECTION) ?
                                                  static_cast<LayerCollection *>(te.directdata) :
                                                  nullptr;
          Collection *collection = outliner_collection_from_tree_element(&te);

          if (layer_collection != nullptr) {
            if (space_outliner->show_restrict_flags & SO_RESTRICT_ENABLE) {
              bt = uiDefIconButR_prop(block,
                                      ui::ButtonType::IconToggle,
                                      ICON_NONE,
                                      int(region->v2d.cur.xmax) - restrict_offsets.enable,
                                      te.ys,
                                      UI_UNIT_X,
                                      UI_UNIT_Y,
                                      &layer_collection_ptr,
                                      props.layer_collection_exclude,
                                      -1,
                                      0,
                                      0,
                                      std::nullopt);
              button_func_set(bt,
                              view_layer__layer_collection_set_flag_recursive_fn,
                              layer_collection,
                              const_cast<char *>("exclude"));
              button_flag_enable(bt, ui::BUT_DRAG_LOCK);
            }

            if (space_outliner->show_restrict_flags & SO_RESTRICT_HIDE) {
              bt = uiDefIconButR_prop(block,
                                      ui::ButtonType::IconToggle,
                                      ICON_NONE,
                                      int(region->v2d.cur.xmax - restrict_offsets.hide),
                                      te.ys,
                                      UI_UNIT_X,
                                      UI_UNIT_Y,
                                      &layer_collection_ptr,
                                      props.layer_collection_hide_viewport,
                                      -1,
                                      0,
                                      0,
                                      TIP_("Temporarily hide in viewport\n"
                                           " \u2022 Ctrl to isolate collection\n"
                                           " \u2022 Shift to set inside collections and objects"));
              button_func_set(bt,
                              view_layer__layer_collection_set_flag_recursive_fn,
                              layer_collection,
                              const_cast<char *>("hide_viewport"));
              button_flag_enable(bt, ui::BUT_DRAG_LOCK);
              if (!props_active.layer_collection_hide_viewport) {
                button_flag_enable(bt, ui::BUT_INACTIVE);
              }
            }

            if (space_outliner->show_restrict_flags & SO_RESTRICT_HOLDOUT) {
              bt = uiDefIconButR_prop(block,
                                      ui::ButtonType::IconToggle,
                                      ICON_NONE,
                                      int(region->v2d.cur.xmax - restrict_offsets.holdout),
                                      te.ys,
                                      UI_UNIT_X,
                                      UI_UNIT_Y,
                                      &layer_collection_ptr,
                                      props.layer_collection_holdout,
                                      -1,
                                      0,
                                      0,
                                      TIP_("Mask out objects in collection from view layer\n"
                                           " \u2022 Ctrl to isolate collection\n"
                                           " \u2022 Shift to set inside collections"));
              button_func_set(bt,
                              view_layer__layer_collection_set_flag_recursive_fn,
                              layer_collection,
                              const_cast<char *>("holdout"));
              button_flag_enable(bt, ui::BUT_DRAG_LOCK);
              if (!props_active.layer_collection_holdout) {
                button_flag_enable(bt, ui::BUT_INACTIVE);
              }
            }

            if (space_outliner->show_restrict_flags & SO_RESTRICT_INDIRECT_ONLY) {
              bt = uiDefIconButR_prop(
                  block,
                  ui::ButtonType::IconToggle,
                  ICON_NONE,
                  int(region->v2d.cur.xmax - restrict_offsets.indirect_only),
                  te.ys,
                  UI_UNIT_X,
                  UI_UNIT_Y,
                  &layer_collection_ptr,
                  props.layer_collection_indirect_only,
                  -1,
                  0,
                  0,
                  TIP_("Objects in collection only contribute indirectly (through shadows and "
                       "reflections) in the view layer\n"
                       " \u2022 Ctrl to isolate collection\n"
                       " \u2022 Shift to set inside collections"));
              button_func_set(bt,
                              view_layer__layer_collection_set_flag_recursive_fn,
                              layer_collection,
                              const_cast<char *>("indirect_only"));
              button_flag_enable(bt, ui::BUT_DRAG_LOCK);
              if (!props_active.layer_collection_indirect_only) {
                button_flag_enable(bt, ui::BUT_INACTIVE);
              }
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
                                    &collection_ptr,
                                    props.collection_hide_viewport,
                                    -1,
                                    0,
                                    0,
                                    TIP_("Globally disable in viewports\n"
                                         " \u2022 Ctrl to isolate collection\n"
                                         " \u2022 Shift to set inside collections and objects"));
            if (layer_collection != nullptr) {
              button_func_set(bt,
                              view_layer__collection_set_flag_recursive_fn,
                              layer_collection,
                              const_cast<char *>("hide_viewport"));
            }
            else {
              button_func_set(bt,
                              scenes__collection_set_flag_recursive_fn,
                              collection,
                              const_cast<char *>("hide_viewport"));
            }
            button_flag_enable(bt, ui::BUT_DRAG_LOCK);
            if (!props_active.collection_hide_viewport) {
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
                                    &collection_ptr,
                                    props.collection_hide_render,
                                    -1,
                                    0,
                                    0,
                                    TIP_("Globally disable in renders\n"
                                         " \u2022 Ctrl to isolate collection\n"
                                         " \u2022 Shift to set inside collections and objects"));
            if (layer_collection != nullptr) {
              button_func_set(bt,
                              view_layer__collection_set_flag_recursive_fn,
                              layer_collection,
                              const_cast<char *>("hide_render"));
            }
            else {
              button_func_set(bt,
                              scenes__collection_set_flag_recursive_fn,
                              collection,
                              const_cast<char *>("hide_render"));
            }
            button_flag_enable(bt, ui::BUT_DRAG_LOCK);
            if (!props_active.collection_hide_render) {
              button_flag_enable(bt, ui::BUT_INACTIVE);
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
                                    &collection_ptr,
                                    props.collection_hide_select,
                                    -1,
                                    0,
                                    0,
                                    TIP_("Disable selection in viewport\n"
                                         " \u2022 Ctrl to isolate collection\n"
                                         " \u2022 Shift to set inside collections and objects"));
            if (layer_collection != nullptr) {
              button_func_set(bt,
                              view_layer__collection_set_flag_recursive_fn,
                              layer_collection,
                              const_cast<char *>("hide_select"));
            }
            else {
              button_func_set(bt,
                              scenes__collection_set_flag_recursive_fn,
                              collection,
                              const_cast<char *>("hide_select"));
            }
            button_flag_enable(bt, ui::BUT_DRAG_LOCK);
            if (!props_active.collection_hide_select) {
              button_flag_enable(bt, ui::BUT_INACTIVE);
            }
          }
        }
      }
    }
    else if (outliner_is_collection_tree_element(&te)) {
      PointerRNA collection_ptr;
      PointerRNA layer_collection_ptr;
      outliner_restrict_properties_collection_set(
          scene, &te, &collection_ptr, &layer_collection_ptr, &props, &props_active);
    }

    if (!te.subtree.is_empty() && TSELEM_OPEN(tselem, space_outliner)) {
      outliner_draw_restrictbuts(
          block, bmain, scene, view_layer, region, space_outliner, &te.subtree, props_active);
    }
  }
}
