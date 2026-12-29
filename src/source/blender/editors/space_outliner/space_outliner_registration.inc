/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Headless QA uses the same builder and persistent store as the region draw. */
static void OUTLINER_OT_mixar_benchmark(wmOperatorType *ot)
{
  ot->name = "Outliner Benchmark";
  ot->idname = "OUTLINER_OT_mixar_benchmark";
  ot->flag = OPTYPE_INTERNAL;
  ot->exec = [](bContext *C, wmOperator *) -> wmOperatorStatus {
    auto *space = CTX_wm_space_outliner(C);
    auto *region = CTX_wm_region(C);
    auto *workspace = CTX_wm_workspace(C);
    auto *scene = CTX_data_scene(C);
    auto *layer = CTX_data_view_layer(C);
    auto *main = CTX_data_main(C);
    if (!G.background || !space || !space->runtime || !region || !region->runtime ||
        region->regiontype != RGN_TYPE_WINDOW || !workspace || !scene || !layer)
    {
      return OPERATOR_CANCELLED;
    }
    BKE_view_layer_synced_ensure(*main, scene, layer);
    const auto flags = region->runtime->do_draw;
    region->runtime->do_draw &= ~RGN_DRAW_NO_REBUILD;
    const double start = BLI_time_now_seconds();
    outliner_build_tree(main, workspace, scene, layer, space, region);
    std::fprintf(stderr, "OUTLINER_BUILD ms=%.3f\n", (BLI_time_now_seconds() - start) * 1000);
    region->runtime->do_draw = flags;
    return space->runtime->tree.is_empty() ? OPERATOR_CANCELLED : OPERATOR_FINISHED;
  };
}

static void outliner_id_remap(ScrArea *area, SpaceLink *slink, const bke::id::IDRemapper &mappings)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(slink);

  if (!space_outliner->treestore) {
    return;
  }

  TreeStoreElem *tselem;
  BLI_mempool_iter iter;
  bool changed = false;
  bool unassigned = false;
  bool remapped = false;

  BLI_mempool_iternew(space_outliner->treestore, &iter);
  while ((tselem = static_cast<TreeStoreElem *>(BLI_mempool_iterstep(&iter)))) {
    switch (mappings.apply(&tselem->id, ID_REMAP_APPLY_DEFAULT)) {
      case ID_REMAP_RESULT_SOURCE_REMAPPED:
        remapped = true;
        changed = true;
        break;
      case ID_REMAP_RESULT_SOURCE_UNASSIGNED:
        changed = true;
        unassigned = true;
        break;
      case ID_REMAP_RESULT_SOURCE_UNAVAILABLE:
      case ID_REMAP_RESULT_SOURCE_NOT_MAPPABLE:
        break;
    }
  }

  /* Note that the Outliner may not be the active editor of the area, and hence not initialized.
   * So runtime data might not have been created yet. */
  if (space_outliner->runtime && space_outliner->runtime->tree_hash && changed) {
    space_outliner->runtime->rebind |= remapped;
    if (unassigned) {
      space_outliner->runtime->index.reset();
    }
    /* rebuild hash table, because it depends on ids too */
    /* postpone a full rebuild because this can be called many times on-free */
    space_outliner->storeflag |= SO_TREESTORE_REBUILD;

    if (unassigned) {
      /* Redraw is needed when removing data for multiple outlines show the same data.
       * without this, the stale data won't get fully flushed when this outliner
       * is not the active outliner the user is interacting with. See #85976. */
      ED_area_tag_redraw(area);
    }
  }
}

static void outliner_foreach_id(SpaceLink *space_link, LibraryForeachIDData *data)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(space_link);
  if (!space_outliner->treestore) {
    return;
  }
  const int data_flags = BKE_lib_query_foreachid_process_flags_get(data);
  const bool is_readonly = (data_flags & IDWALK_READONLY) != 0;
  const bool allow_pointer_access = (data_flags & IDWALK_NO_ORIG_POINTERS_ACCESS) == 0;

  bool changed = false;
  BLI_mempool_iter iter;
  BLI_mempool_iternew(space_outliner->treestore, &iter);
  while (TreeStoreElem *tselem = static_cast<TreeStoreElem *>(BLI_mempool_iterstep(&iter))) {
    ID *prior = tselem->id;
    /* Do not try to restore non-ID pointers (drivers/sequence/etc.). */
    if (TSE_IS_REAL_ID(tselem)) {
      /* NOTE: Outliner ID pointers are never `IDWALK_CB_DIRECT_WEAK_LINK`, they should never
       * enforce keeping a reference to some linked data. They do need to be explicitly ignored by
       * writefile code though. */
      const LibraryForeachIDCallbackFlag cb_flag =
          IDWALK_CB_WRITEFILE_IGNORE | ((tselem->id != nullptr && allow_pointer_access &&
                                         (tselem->id->flag & ID_FLAG_EMBEDDED_DATA) != 0) ?
                                            IDWALK_CB_EMBEDDED_NOT_OWNING :
                                            IDWALK_CB_NOP);
      BKE_LIB_FOREACHID_PROCESS_ID(data, tselem->id, cb_flag);
    }
    else if (!is_readonly) {
      tselem->id = nullptr;
    }
    changed |= prior != tselem->id;
  }
  if (!is_readonly) {
    if (space_outliner->runtime) {
      space_outliner->runtime->rebind = true;
    }
    /* Only the persistent keys affect the hash. Body swaps still require
     * a complete comparison and rebinding before a no-rebuild redraw. */
    if (changed) {
      space_outliner->storeflag |= SO_TREESTORE_REBUILD;
    }
  }
}

static void outliner_deactivate(ScrArea *area)
{
  /* Remove hover highlights */
  SpaceOutliner *space_outliner = area->spacedata.first_as<SpaceOutliner>();
  outliner_flag_set(*space_outliner, TSE_HIGHLIGHTED_ANY, false);
  ED_region_tag_redraw_no_rebuild(BKE_area_find_region_type(area, RGN_TYPE_WINDOW));
}

static void outliner_space_blend_read_data(BlendDataReader *reader, SpaceLink *sl)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(sl);
  space_outliner->runtime = MEM_new<SpaceOutliner_Runtime>(__func__);

  /* use #BLO_read_struct_no_us and do not free old memory avoiding double
   * frees and use of freed memory. this could happen because of a
   * bug fixed in revision 58959 where the treestore memory address
   * was not unique */
  TreeStore *ts = reinterpret_cast<TreeStore *>(space_outliner->treestore);
  space_outliner->treestore = nullptr;
  if (BLO_read_struct_no_us(reader, TreeStore, &ts)) {
    TreeStoreElem *elems = ts->data;
    BLO_read_struct_array_no_us(reader, TreeStoreElem, &elems, ts->usedelem);

    space_outliner->treestore = BLI_mempool_create(
        sizeof(TreeStoreElem), ts->usedelem, 512, BLI_MEMPOOL_ALLOW_ITER);
    if (ts->usedelem && elems) {
      for (int i = 0; i < ts->usedelem; i++) {
        TreeStoreElem *new_elem = static_cast<TreeStoreElem *>(
            BLI_mempool_alloc(space_outliner->treestore));
        *new_elem = elems[i];
      }
    }
    /* we only saved what was used */
    space_outliner->storeflag |= SO_TREESTORE_CLEANUP; /* at first draw */
  }
  space_outliner->runtime->tree.clear_no_delete();
}

static void outliner_space_blend_read_after_liblink(BlendLibReader * /*reader*/,
                                                    ID * /*parent_id*/,
                                                    SpaceLink *sl)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(sl);

  if (space_outliner->treestore) {
    TreeStoreElem *tselem;
    BLI_mempool_iter iter;

    BLI_mempool_iternew(space_outliner->treestore, &iter);
    while ((tselem = static_cast<TreeStoreElem *>(BLI_mempool_iterstep(&iter)))) {
      if (!TSE_IS_REAL_ID(tselem)) {
        tselem->id = nullptr;
      }
    }
    /* rebuild hash table, because it depends on ids too */
    space_outliner->storeflag |= SO_TREESTORE_REBUILD;
  }
}

static void write_space_outliner(BlendWriter *writer, const SpaceOutliner *space_outliner)
{
  BLI_mempool *ts = space_outliner->treestore;
  constexpr eSpaceOutliner_StoreFlag runtime_store_flags = SO_TREESTORE_CLEANUP |
                                                           SO_TREESTORE_REBUILD;

  if (ts) {
    const int elems = BLI_mempool_len(ts);
    /* linearize mempool to array */
    TreeStoreElem *data = elems ? static_cast<TreeStoreElem *>(
                                      BLI_mempool_as_arrayN(ts, "TreeStoreElem")) :
                                  nullptr;

    if (data) {
      writer->write_struct_cast<SpaceOutliner>(
          space_outliner, [](BlendStructWriter<SpaceOutliner> &struct_writer) {
            struct_writer.shallow_data.runtime = nullptr;
            struct_writer.shallow_data.storeflag &= ~runtime_store_flags;
          });

      /* To store #TreeStore (instead of the mempool), two unique memory addresses are needed,
       * which can be used to identify the data on read:
       * 1) One for the #TreeStore data itself.
       * 2) One for the array of #TreeStoreElem's inside #TreeStore (#TreeStore.data).
       *
       * For 1) we just use the mempool's address (#SpaceOutliner::treestore).
       * For 2) we don't have such a direct choice. We can't just use the array's address from
       * above, since that may not be unique over all Outliners. So instead use an address relative
       * to 1).
       */
      /* TODO the mempool could be moved to #SpaceOutliner_Runtime so that #SpaceOutliner could
       * hold the #TreeStore directly. */

      /* Address relative to the tree-store, as noted above. */
      void *data_addr = static_cast<void *> POINTER_OFFSET(ts, sizeof(void *));
      /* There should be plenty of memory addresses within the mempool data that we can point into,
       * just double-check we don't potentially end up with a memory address that another DNA
       * struct might use. Assumes BLI_mempool uses the guarded allocator. */
      BLI_assert(MEM_allocN_len(ts) >= sizeof(void *) * 2);

      TreeStore ts_flat = {0};
      ts_flat.usedelem = elems;
      ts_flat.totelem = elems;
      ts_flat.data = static_cast<TreeStoreElem *>(data_addr);

      writer->write_struct_at_address(ts, &ts_flat);
      writer->write_struct_array_at_address(elems, data_addr, data);

      MEM_delete(data);
    }
    else {
      writer->write_struct_cast<SpaceOutliner>(
          space_outliner, [](BlendStructWriter<SpaceOutliner> &struct_writer) {
            struct_writer.shallow_data.treestore = nullptr;
            struct_writer.shallow_data.runtime = nullptr;
            struct_writer.shallow_data.storeflag &= ~runtime_store_flags;
          });
    }
  }
  else {
    writer->write_struct_cast<SpaceOutliner>(
        space_outliner, [](BlendStructWriter<SpaceOutliner> &struct_writer) {
          struct_writer.shallow_data.runtime = nullptr;
          struct_writer.shallow_data.storeflag &= ~runtime_store_flags;
        });
  }
}

static void outliner_space_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(sl);
  write_space_outliner(writer, space_outliner);
}

}  // namespace ed::outliner

void ED_spacetype_outliner()
{
  using namespace blender::ed::outliner;

  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  ARegionType *art;

  st->spaceid = SPACE_OUTLINER;
  STRNCPY_UTF8(st->name, "Outliner");
  st->struct_size = sizeof(SpaceOutliner);

  st->create = outliner_create;
  st->free = outliner_free;
  st->init = outliner_init;
  st->duplicate = outliner_duplicate;
  st->operatortypes = []() {
    outliner_operatortypes();
    if (G.background) {
      WM_operatortype_append(OUTLINER_OT_mixar_benchmark);
    }
  };
  st->keymap = outliner_keymap;
  st->dropboxes = outliner_dropboxes;
  st->id_remap = outliner_id_remap;
  st->foreach_id = outliner_foreach_id;
  st->deactivate = outliner_deactivate;
  st->blend_read_data = outliner_space_blend_read_data;
  st->blend_read_after_liblink = outliner_space_blend_read_after_liblink;
  st->blend_write = outliner_space_blend_write;

  /* regions: main window */
  art = MEM_new_zeroed<ARegionType>("spacetype outliner region");
  art->regionid = RGN_TYPE_WINDOW;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D;

  art->init = outliner_main_region_init;
  art->draw = outliner_main_region_draw;
  art->free = outliner_main_region_free;
  art->listener = outliner_main_region_listener;
  art->message_subscribe = outliner_main_region_message_subscribe;
  art->context = outliner_main_region_context;
  BLI_addhead(&st->regiontypes, art);

  /* regions: header */
  art = MEM_new_zeroed<ARegionType>("spacetype outliner header region");
  art->regionid = RGN_TYPE_HEADER;
  art->prefsizey = HEADERY;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D | ED_KEYMAP_HEADER;

  art->init = outliner_header_region_init;
  art->draw = outliner_header_region_draw;
  art->free = outliner_header_region_free;
  art->listener = outliner_header_region_listener;
  BLI_addhead(&st->regiontypes, art);

  BKE_spacetype_register(std::move(st));
}

}  // namespace blender
