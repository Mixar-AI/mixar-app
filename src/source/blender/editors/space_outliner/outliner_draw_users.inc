/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */


struct UserTooltip_Store {
  bool has_fake_user;
  bool is_linked;
  int real_users;
};

static std::string user_tooltip_func(bContext * /*C*/, void *argN, const StringRef /*tip*/)
{
  const UserTooltip_Store *arg = static_cast<UserTooltip_Store *>(argN);
  const bool has_fake_user = arg->has_fake_user;
  const bool is_linked = arg->is_linked;
  const int real_users = arg->real_users;

  if (has_fake_user) {
    return is_linked ? TIP_("Item is protected from deletion") :
                       TIP_("Click to remove protection from deletion");
  }

  if (real_users) {
    return is_linked ? TIP_("Item is not protected from deletion") :
                       TIP_("Click to add protection from deletion");
  }

  return is_linked ?
             TIP_("Item has no users and will be removed") :
             TIP_("Item has no users and will be removed.\nClick to protect from deletion");
}

static void outliner_draw_userbuts(ui::Block *block,
                                   const ARegion *region,
                                   const SpaceOutliner *space_outliner)
{
  const int xmax_offset = ELEM(space_outliner->outlinevis, SO_VIEW_LAYER, SO_SCENES) ?
                              int(UI_UNIT_X + V2D_SCROLL_WIDTH) :
                              int(OL_TOG_USER_BUTS_USERS);

  const auto draw_user = [&](const TreeElement *te) {
    if (!outliner_is_element_in_view(te, &region->v2d)) {
      return;
    }

    const TreeStoreElem *tselem = TREESTORE(te);

    if (tselem->type != TSE_SOME_ID && tselem->type != TSE_LAYER_COLLECTION) {
      return;
    }

    ID *id = tselem->id;
    if (!id || id->tag & ID_TAG_EXTRAUSER) {
      return;
    }

    ui::Button *bt;
    const int real_users = id->us - ID_FAKE_USERS(id);
    const bool has_fake_user = id->flag & ID_FLAG_FAKEUSER;
    const bool is_linked = ID_IS_LINKED(id);
    const bool is_object = GS(id->name) == ID_OB;
    char overlay[5];
    BLI_str_format_integer_unit(overlay, id->us);

    if (is_object) {
      bt = uiDefBut(block,
                    ui::ButtonType::But,
                    overlay,
                    int(region->v2d.cur.xmax - xmax_offset),
                    te->ys,
                    UI_UNIT_X,
                    UI_UNIT_Y,
                    nullptr,
                    0.0,
                    0.0,
                    TIP_("Number of users"));
    }
    else {
      PointerRNA idptr = RNA_id_pointer_create(id);
      bt = uiDefIconButR(block,
                         ui::ButtonType::IconToggle,
                         ICON_FAKE_USER_OFF,
                         int(region->v2d.cur.xmax - xmax_offset),
                         te->ys,
                         UI_UNIT_X,
                         UI_UNIT_Y,
                         &idptr,
                         "use_fake_user",
                         -1,
                         0,
                         0,
                         nullptr);

      UserTooltip_Store *tip_arg = MEM_new_uninitialized<UserTooltip_Store>(__func__);
      tip_arg->has_fake_user = has_fake_user;
      tip_arg->is_linked = is_linked;
      tip_arg->real_users = real_users;
      button_func_tooltip_set(bt, user_tooltip_func, tip_arg, MEM_delete_void);

      if (is_linked) {
        blender::ui::button_disable(bt,
                                    "Cannot edit fake user on a linked datablock, consider "
                                    "referencing it through a Custom Property");
      }
      else {
        /* Allow _inaccurate_ dragging over multiple toggles. */
        button_flag_enable(bt, ui::BUT_DRAG_LOCK);
      }

      if (!real_users && !has_fake_user) {
        uchar overlay_color[4];
        ui::theme::get_color_4ubv(TH_REDALERT, overlay_color);
        button_icon_indicator_color_set(bt, overlay_color);
      }
      button_icon_indicator_set(bt, overlay);
    }
  };
  if (const MixarTree *idx = mixar_slice(space_outliner)) {
    for (int i = idx->first; i < idx->end; ++i) {
      draw_user(idx->rows[i]);
    }
  }
  else {
    tree_iterator::all_open(*space_outliner, draw_user);
  }
}

static void outliner_draw_overrides_rna_buts(ui::Block *block,
                                             const ARegion *region,
                                             const SpaceOutliner *space_outliner,
                                             const ListBaseT<TreeElement> *lb,
                                             const int x)
{
  const float pad_x = 2.0f * UI_SCALE_FAC;
  const float pad_y = 0.5f * U.pixelsize;
  const float item_max_width = round_fl_to_int(OL_RNA_COL_SIZEX - 2 * pad_x);
  const float item_height = round_fl_to_int(UI_UNIT_Y - 2.0f * pad_y);

  for (const TreeElement &te : *lb) {
    const TreeStoreElem *tselem = TREESTORE(&te);
    if (TSELEM_OPEN(tselem, space_outliner)) {
      outliner_draw_overrides_rna_buts(block, region, space_outliner, &te.subtree, x);
    }

    if (!outliner_is_element_in_view(&te, &region->v2d)) {
      continue;
    }
    TreeElementOverridesProperty *override_elem = tree_element_cast<TreeElementOverridesProperty>(
        &te);
    if (!override_elem) {
      continue;
    }

    if (!override_elem->is_rna_path_valid) {
      ui::Button *but = uiDefBut(block,
                                 ui::ButtonType::Label,
                                 override_elem->rna_path,
                                 x + pad_x,
                                 te.ys + pad_y,
                                 item_max_width,
                                 item_height,
                                 nullptr,
                                 0.0f,
                                 0.0f,
                                 "");
      button_flag_enable(but, ui::BUT_REDALERT);
      continue;
    }

    if (const TreeElementOverridesPropertyOperation *override_op_elem =
            tree_element_cast<TreeElementOverridesPropertyOperation>(&te))
    {
      StringRefNull op_label = override_op_elem->get_override_operation_label();
      if (!op_label.is_empty()) {
        StringRefNull op_tooltip = override_op_elem->get_override_operation_tooltip();
        uiDefBut(block,
                 ui::ButtonType::Label,
                 op_label,
                 x + pad_x,
                 te.ys + pad_y,
                 item_max_width,
                 item_height,
                 nullptr,
                 0,
                 0,
                 op_tooltip);
        continue;
      }
    }

    PointerRNA *ptr = &override_elem->override_rna_ptr;
    PropertyRNA *prop = &override_elem->override_rna_prop;
    const PropertyType prop_type = RNA_property_type(prop);

    ui::Button *auto_but = uiDefAutoButR(block,
                                         ptr,
                                         prop,
                                         -1,
                                         (prop_type == PROP_ENUM) ? std::nullopt :
                                                                    std::optional(""),
                                         ICON_NONE,
                                         x + pad_x,
                                         te.ys + pad_y,
                                         item_max_width,
                                         item_height);
    /* Added the button successfully, nothing else to do. Otherwise, cases for multiple buttons
     * need to be handled. */
    if (auto_but) {
      continue;
    }

    if (!auto_but) {
      /* TODO what if the array is longer, and doesn't fit nicely? What about multi-dimension
       * arrays? */
      uiDefAutoButsArrayR(
          block, ptr, prop, ICON_NONE, x + pad_x, te.ys + pad_y, item_max_width, item_height);
    }
  }
}

static bool outliner_but_identity_cmp_context_id_fn(const ui::Button *a, const ui::Button *b)
{
  const std::optional<int64_t> session_uid_a = button_context_int_get(a, "session_uid");
  const std::optional<int64_t> session_uid_b = button_context_int_get(b, "session_uid");
  if (!session_uid_a || !session_uid_b) {
    return false;
  }
  /* Using session UID to compare is safer than using the pointer. */
  return session_uid_a == session_uid_b;
}

static void outliner_draw_overrides_restrictbuts(Main *bmain,
                                                 ui::Block *block,
                                                 const ARegion *region,
                                                 const SpaceOutliner *space_outliner,
                                                 const ListBaseT<TreeElement> *lb,
                                                 const int x)
{
  for (const TreeElement &te : *lb) {
    const TreeStoreElem *tselem = TREESTORE(&te);
    if (TSELEM_OPEN(tselem, space_outliner)) {
      outliner_draw_overrides_restrictbuts(bmain, block, region, space_outliner, &te.subtree, x);
    }

    if (!outliner_is_element_in_view(&te, &region->v2d)) {
      continue;
    }
    TreeElementID *te_id = tree_element_cast<TreeElementID>(&te);
    if (!te_id) {
      continue;
    }

    ID &id = te_id->get_ID();
    if (ID_IS_LINKED(&id)) {
      continue;
    }
    if (!ID_IS_OVERRIDE_LIBRARY(&id)) {
      /* Some items may not be liboverrides, e.g. the root item for all linked libraries (see
       * #TreeDisplayOverrideLibraryHierarchies::build_tree). */
      continue;
    }

    const bool is_system_override = BKE_lib_override_library_is_system_defined(bmain, &id);
    const BIFIconID icon = is_system_override ? ICON_LIBRARY_DATA_OVERRIDE_NONEDITABLE :
                                                ICON_LIBRARY_DATA_OVERRIDE;
    ui::Button *but = uiDefIconButO(block,
                                    ui::ButtonType::But,
                                    "ED_OT_lib_id_override_editable_toggle",
                                    wm::OpCallContext::ExecDefault,
                                    icon,
                                    x,
                                    te.ys,
                                    UI_UNIT_X,
                                    UI_UNIT_Y,
                                    "");
    /* "id" is used by the operator #ED_OT_lib_id_override_editable_toggle. */
    PointerRNA idptr = RNA_id_pointer_create(&id);
    button_context_ptr_set(block, but, "id", &idptr);

    /* "session_uid" is used to compare buttons (in redraws). */
    button_context_int_set(block, but, "session_uid", id.session_uid);
    button_func_identity_compare_set(but, outliner_but_identity_cmp_context_id_fn);

    button_flag_enable(but, ui::BUT_DRAG_LOCK);
  }
}

static void outliner_draw_separator(ARegion *region, const int x)
{
  View2D *v2d = &region->v2d;

  GPU_line_width(1.0f);

  uint pos = GPU_vertformat_attr_add(immVertexFormat(), "pos", gpu::VertAttrType::SFLOAT_32_32);
  immBindBuiltinProgram(GPU_SHADER_3D_UNIFORM_COLOR);
  immUniformThemeColorShadeAlpha(TH_BACK, -15, -200);

  immBegin(GPU_PRIM_LINES, 2);

  immVertex2f(pos, x, v2d->cur.ymax);
  immVertex2f(pos, x, v2d->cur.ymin);

  immEnd();

  immUnbindProgram();
}

static void outliner_draw_rnabuts(ui::Block *block,
                                  ARegion *region,
                                  SpaceOutliner *space_outliner,
                                  int sizex)
{
  PointerRNA ptr;
  PropertyRNA *prop;

  tree_iterator::all_open(*space_outliner, [&](TreeElement *te) {
    TreeStoreElem *tselem = TREESTORE(te);

    if (!outliner_is_element_in_view(te, &region->v2d)) {
      return;
    }

    if (TreeElementRNAProperty *te_rna_prop = tree_element_cast<TreeElementRNAProperty>(te)) {
      ptr = te_rna_prop->get_pointer_rna();
      prop = te_rna_prop->get_property_rna();

      if (!TSELEM_OPEN(tselem, space_outliner)) {
        if (RNA_property_type(prop) == PROP_POINTER) {
          ui::Button *but = uiDefAutoButR(block,
                                          &ptr,
                                          prop,
                                          -1,
                                          "",
                                          ICON_NONE,
                                          sizex,
                                          te->ys,
                                          OL_RNA_COL_SIZEX,
                                          UI_UNIT_Y - 1);
          button_flag_enable(but, ui::BUT_DISABLED);
        }
        else if (RNA_property_type(prop) == PROP_ENUM) {
          uiDefAutoButR(block,
                        &ptr,
                        prop,
                        -1,
                        std::nullopt,
                        ICON_NONE,
                        sizex,
                        te->ys,
                        OL_RNA_COL_SIZEX,
                        UI_UNIT_Y - 1);
        }
        else {
          uiDefAutoButR(block,
                        &ptr,
                        prop,
                        -1,
                        "",
                        ICON_NONE,
                        sizex,
                        te->ys,
                        OL_RNA_COL_SIZEX,
                        UI_UNIT_Y - 1);
        }
      }
    }
    else if (TreeElementRNAArrayElement *te_rna_array_elem =
                 tree_element_cast<TreeElementRNAArrayElement>(te))
    {
      ptr = te_rna_array_elem->get_pointer_rna();
      prop = te_rna_array_elem->get_property_rna();

      uiDefAutoButR(block,
                    &ptr,
                    prop,
                    te->index,
                    "",
                    ICON_NONE,
                    sizex,
                    te->ys,
                    OL_RNA_COL_SIZEX,
                    UI_UNIT_Y - 1);
    }
  });
}

static void outliner_buttons(const bContext *C,
                             ui::Block *block,
                             ARegion *region,
                             const float restrict_column_width,
                             TreeElement *te)
{
  ui::Button *bt;
  TreeStoreElem *tselem;
  int spx, dx, len;

  tselem = TREESTORE(te);

  BLI_assert(tselem->flag & TSE_TEXTBUT);
  /* If we add support to rename Sequence, need change this. */

  if (tselem->type == TSE_EBONE) {
    len = sizeof(EditBone::name);
  }
  else if (tselem->type == TSE_MODIFIER) {
    len = sizeof(ModifierData::name);
  }
  else if (tselem->id && GS(tselem->id->name) == ID_LI) {
    len = sizeof(Library::filepath);
  }
  else {
    len = MAX_ID_NAME - 2;
  }

  spx = te->xs + 1.8f * UI_UNIT_X;
  dx = region->v2d.cur.xmax - (spx + restrict_column_width + 0.2f * UI_UNIT_X);

  bt = uiDefBut(block,
                ui::ButtonType::Text,
                "",
                spx,
                te->ys,
                dx,
                UI_UNIT_Y - 1,
                (void *)te->name,
                1.0,
                float(len),
                "");
  /* Handle undo through the #template_id_cb set below. Default undo handling from the button
   * code (see #apply_but_undo) would not work here, as the new name is not yet applied to the
   * ID. */
  button_flag_disable(bt, ui::BUT_UNDO);
  text_button_func_rename_set(bt, [tselem](bContext &C, StringRefNull oldname) {
    namebutton_fn(&C, tselem, oldname.c_str());
  });

  /* Returns false if button got removed. */
  if (false == button_active_only(C, region, block, bt)) {
    tselem->flag &= ~TSE_TEXTBUT;

    /* Bad! (notifier within draw) without this, we don't get a refresh. */
    WM_event_add_notifier(C, NC_SPACE | ND_SPACE_OUTLINER, nullptr);
  }
}
