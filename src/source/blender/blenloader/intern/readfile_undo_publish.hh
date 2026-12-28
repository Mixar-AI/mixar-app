/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside undo_batch::Batch. */
  void publish(Main &incoming, Main &outgoing)
  {
    UndoProfile detail, swap;
    Policy::detach(main);
    /* No retained pointer can follow a removal. The only exceptions to
     * the ordinary ID traversal are collection runtime parent lists, which
     * are rebuilt before we release outgoing. */
    for (ID *id : removed) {
      BKE_undo_tabs_partial_record(*id);
      BKE_main_namemap_remove_id(main, *id);
      BLI_remlink(which_libbase(&main, id->id_type()), id);
      BLI_addtail(which_libbase(&outgoing, id->id_type()), id);
    }
    Vector<ID *> originals;
    for (const Change &item : changes) {
      if (ID *id = item.original) {
        originals.append(id);
        if (!STREQ(id->name, item.decoded->name)) {
          BKE_main_namemap_remove_id(main, *id);
        }
        BLI_remlink(which_libbase(&main, id->id_type()), id);
        BLI_addtail(which_libbase(&outgoing, id->id_type()), id);
      }
    }
    swap.mark("swap_detach");
    /* Preserve the same caches as the complete reader, but register only
     * the owners being replaced. The regular swap keeps embedded addresses. */
    blo_cache_storage_init(fd, &outgoing);
    swap.mark("swap_cache_index");
    /* Only after commit. Keep the interpreter lock out of native remapping. */
    BKE_undo_tabs_batch_release_views(originals);
    swap.mark("swap_views");
    const bool profile = UndoProfile::enabled();
    double record_ms = 0, cache_ms = 0, restore_ms = 0, name_ms = 0, peak_ms = 0;
    uint32_t peak_uid = 0;
    auto clock = [&]() { return profile ? BLI_time_now_seconds() * 1000 : 0.0; };
    for (const Change &item : changes) {
      ID *id = item.decoded;
      const double start = clock();
      BKE_undo_tabs_partial_record(*id);
      const double recorded = clock();
      if (BKE_idtype_get_info_from_id(id)->foreach_cache) {
        BKE_idtype_id_foreach_cache(id, blo_cache_storage_entry_restore_in_new, fd->cache_storage);
      }
      const double cached = clock();
      const bool register_name = !item.original || !STREQ(id->name, item.original->name);
      if (ID *original = item.original) {
        read_libblock_undo_restore_at_old_address(fd, &incoming, id, original);
        if (original->id_type() == ID_SCE) {
          auto &a = id_cast<Scene *>(original)->view_layers;
          auto &b = id_cast<Scene *>(id)->view_layers;
          restore_layers(a, b);
        }
      }
      const double restored = clock();
      if (register_name) {
        id = item.original ? item.original : id;
        char name[MAX_ID_NAME - 2];
        STRNCPY(name, id->name + 2);
        const bool renamed = BKE_main_namemap_get_unique_name(main, *id, name);
        BLI_assert(!renamed);
        UNUSED_VARS_NDEBUG(renamed);
      }
      if (profile) {
        const double end = clock();
        record_ms += recorded - start;
        cache_ms += cached - recorded;
        restore_ms += restored - cached;
        name_ms += end - restored;
        if (end - start > peak_ms) {
          peak_ms = end - start;
          peak_uid = id->session_uid;
        }
      }
    }
    swap.mark("swap_restore_ids");
    if (profile) {
      std::fprintf(stderr,
                   "UNDO_PROFILE swap_replaced=%lld swap_new=%lld swap_removed=%lld "
                   "record_ms=%.3f cache_ms=%.3f restore_ms=%.3f name_ms=%.3f "
                   "peak_uid=%u peak_ms=%.3f\n",
                   static_cast<long long>(originals.size()),
                   static_cast<long long>(changes.size() - originals.size()),
                   static_cast<long long>(removed.size()), record_ms, cache_ms, restore_ms,
                   name_ms, peak_uid, peak_ms);
    }
    detail.mark("batch_swap");
    lib_link_all(fd, &incoming);
    BLO_readfile_id_runtime_data_free_all(incoming);
    bool trees = false;
    for (const Change &item : changes) {
      ID *id = item.original ? item.original : item.decoded;
      trees |= Policy::standalone_tree(id->id_type()) || bke::node_tree_from_id(id) != nullptr;
      BKE_undo_tabs_batch_restored(*id);
      BLI_remlink(which_libbase(&incoming, id->id_type()), id);
      ListBaseT<ID> *lb = which_libbase(&main, id->id_type());
      BLI_addtail(lb, id);
      /* The target is in Main list order. A neighbour may have been
       * skipped as foreign. Use a hint only for an already inserted ID. */
      ID *hint = item.predecessor ? lookup(item.predecessor) : nullptr;
      id_sort_by_name(lb, id, hint);
    }
    for (const auto &tag : tags) {
      tag.id->recalc = tag.recalc;
      if (tag.selection) {
        Object *ob = id_cast<Object *>(tag.id);
        memcpy(&ob->flag, tag.selection + offsetof(Object, flag), sizeof(ob->flag));
        memcpy(&ob->base_flag, tag.selection + offsetof(Object, base_flag), sizeof(ob->base_flag));
        tag.id->recalc |= ID_RECALC_SELECT | ID_RECALC_SYNC_TO_EVAL;
      }
      tag.id->recalc_up_to_undo_push = tag.up_to;
      tag.id->recalc_after_undo_push = 0;
    }
    detail.mark("batch_link_sort");
    blo_cache_storage_old_bmain_clear(fd, &outgoing);
    main.need_preview_render_restart |= incoming.need_preview_render_restart;
    animrig::Slot::users_invalidate(main);
    BKE_main_collections_parent_relations_rebuild(&main);
    invalidate_collections(main);
    if (trees) {
      auto dirty_objects = [&]() {
        int count = 0;
        if (UndoProfile::enabled()) {
          for (const Object &ob : main.objects) {
            count += bool(ob.id.recalc & ID_RECALC_GEOMETRY);
          }
        }
        return count;
      };
      const int before = dirty_objects();
      bke::node_tree_update_all_new(main);
      if (UndoProfile::enabled()) {
        std::fprintf(stderr, "UNDO_PROFILE tree_geometry_delta=%d before_trees=%d\n",
                     dirty_objects() - before, before);
      }
    }
    detail.mark("batch_caches_trees");
    for (const Change &item : changes) {
      ID *id = item.original ? item.original : item.decoded;
      id->tag &= ~ID_TAG_NEW;
    }
    BKE_collections_after_lib_link(&main);
    Policy::sync(main);
    BKE_scene_set_background(&main, active);
    if constexpr (Policy::multiple_layers) {
      Policy::sync_displayed_layer(*active);
    }
    /* Final links are settled. The object-mode editor/graph restore
     * changes runtime tags and UI, neither is an ownership edge. */
    detail.mark("batch_layers");
    UndoProfile phase;
    BKE_undo_tabs_restore_users(&main, true);
    phase.mark("batch_users_owners");
  }
