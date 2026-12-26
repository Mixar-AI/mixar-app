/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included in readfile.cc, inside blender. Only trusted, native, in-process
 * memfiles. There is one live database and two private lists of changed
 * owners. Neither scratch Main ever owns the survivors or the UI. */
namespace undo_batch {

static bool decline(const char *reason, uint32_t uid)
{
  if (UndoProfile::enabled()) {
    std::fprintf(stderr, "UNDO_PROFILE batch_declined=%s uid=%u\n", reason, uid);
  }
  return false;
}

/* A cached instance expansion can contain a retired object even when the
 * direct children are byte-identical. Clear populated caches on BOTH reader
 * paths after rebuilding parent links. The blanket Main cache helper tags
 * every collection for geometry evaluation, including empty caches. */
static void invalidate_collections(Main &main)
{
  for (Collection &collection : main.collections) {
    if (collection.id.tag & ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE) {
      BKE_collection_object_cache_free(&main, &collection, 0);
    }
    else if (collection.flag &
             (COLLECTION_HAS_OBJECT_CACHE | COLLECTION_HAS_OBJECT_CACHE_INSTANCED))
    {
      BKE_collection_object_cache_free(&main, &collection, LIB_ID_CREATE_NO_DEG_TAG);
    }
  }
}

struct Change {
  const MemFileChunk *run;
  ID *original;
  uint32_t predecessor;
  ID *decoded = nullptr;
};

struct Batch {
  Main &main;
  FileData *fd;
  Vector<Change> changes;
  Vector<ID *> removed;
  Vector<ID *> foreign;
  struct Tags {
    ID *id;
    int recalc;
    unsigned int up_to;
    const char *selection = nullptr;
  };
  Vector<Tags> tags;

  Batch(Main &main, FileData *fd) : main(main), fd(fd) {}

  static bool supported(const ID &id)
  {
    return ELEM(id.id_type(), ID_SCE, ID_GR, ID_ME, ID_OB, ID_MA) && !id.override_library &&
           !id.asset_data && !ID_IS_LINKED(&id) && !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id);
  }

  /* Resolve saved keys, including resurrected owners at different live
   * addresses. UID lookup for scene_undo_preserve also includes UI IDs
   * which were not in the target. Never dereference a file address. */
  ID *lookup(uint32_t uid) const
  {
    if (ID *live = UndoRunReader::get(fd->file)->batch_lookup(uid)) {
      return live;
    }
    return BKE_main_idmap_lookup_uid(fd->new_idmap_uid, uid);
  }

  bool plan(Span<ID *> ids, const MemFile &file)
  {
    /* One resolver for both staging and linking. The existing proof
     * already knows which live UIDs have no destination. */
    for (ID *id : ids) {
      if (!id->session_uid) {
        return decline("unset uid", 0);
      }
      if (!BKE_undo_tabs_batch_absent(id->session_uid)) {
        BKE_main_idmap_insert_id(fd->new_idmap_uid, id);
        continue;
      }
      const IDTypeInfo *type = BKE_idtype_get_info_from_id(id);
      if ((type->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO) ||
          BKE_undo_tabs_partial_decide(id->session_uid, true) != UndoPartialDecision::Restore)
      {
        foreign.append(id);
        BKE_main_idmap_insert_id(fd->new_idmap_uid, id);
        continue;
      }
      if (!supported(*id) || id->id_type() == ID_SCE ||
          (id->id_type() == ID_ME && id_cast<Mesh *>(id)->key) ||
          (id->id_type() == ID_OB && !ELEM(id_cast<Object *>(id)->type, OB_MESH, OB_EMPTY)))
      {
        return decline("unsupported removal", id->session_uid);
      }
      if (BKE_undo_tabs_mode_dependency(*id)) {
        return decline("mode removal", id->session_uid);
      }
      removed.append(id);
    }
    const size_t dense = UndoRunReader::get(fd->file)->batch_size;
    fd->libmap->map.reserve(ids.size() + dense / 2);
    UndoRunReader cursor = *UndoRunReader::get(fd->file);
    uint32_t previous = 0;
    int previous_type = 0;
    for (const MemFileChunk &run : file.chunks) {
      const uint32_t uid = run.id_session_uid;
      if (!uid || uid == previous) {
        continue;
      }
      const uint32_t prior = previous;
      previous = uid;
      cursor.chunk = &run;
      cursor.pos = 0;
      const auto head = cursor.probe_header(fd->blender_header.bhead_type());
      if (!head || !head->old || head->nr != 1 || cursor.chunk != &run ||
          head->len < int64_t(sizeof(ID)) || size_t(head->len) > run.size - cursor.pos)
      {
        return decline("run prefix", uid);
      }
      ID stored{};
      memcpy(&stored, run.buf + cursor.pos, sizeof(ID));
      const IDTypeInfo *type = BKE_idtype_get_info_from_id(&stored);
      /* Mirror blo_read_file_internal before validating the native type.
       * screen_blend_write alone specifies a compatibility file code. */
      const int code = head->code == ID_SCRN ? int(ID_SCR) : head->code;
      ID *id = lookup(uid);
      /* check_libraries certified the complete suffix, including pins and
       * ownership, before exposing the index. Resolve placeholders by the
       * real ID code. They carry only ID, never a body to direct-link. */
      if (code == ID_LI || stored.lib || code == ID_LINK_PLACEHOLDER) {
        const bool placeholder = code == ID_LINK_PLACEHOLDER;
        const bool packed = stored.flag & ID_FLAG_LINKED_AND_PACKED;
        if (!type || !id || head->old != id || stored.session_uid != uid ||
            id->id_type() != stored.id_type() || id->lib != stored.lib ||
            (code == ID_LI ? (stored.lib || packed) : (!stored.lib || placeholder == packed)) ||
            (placeholder ? head->len != int64_t(sizeof(ID)) :
                           code != type->id_code || head->len != int64_t(type->struct_size)))
        {
          return decline("library binding", uid);
        }
        foreign.append(id);
        oldnewmap_lib_insert(fd, head->old, id, type->id_code);
        if (packed && !(type->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO) &&
            BKE_undo_tabs_partial_decide(uid, true) == UndoPartialDecision::Restore)
        {
          tags.append({id, direct_link_id_restore_recalc(fd, &stored, id, true),
                       uint(stored.recalc_up_to_undo_push)});
        }
        continue;
      }
      if (!type || stored.session_uid != uid || type->id_code != code ||
          int64_t(type->struct_size) != head->len || stored.lib ||
          (stored.flag & ID_FLAG_LINKED_AND_PACKED))
      {
        return decline("ID layout", uid);
      }
      const uint32_t predecessor = previous_type == code ? prior : 0;
      previous_type = code;
      if (id && (ID_IS_LINKED(id) || id->id_type() != stored.id_type())) {
        return decline("ID type", uid);
      }
      /* Screens, workspaces, window managers and brushes are live-only.
       * Map saved keys to surviving IDs. A closed window has no mapping.
       * Never direct-link saved UI, even if the owner map claims it. */
      if (type->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO) {
        if (id) {
          foreign.append(id);
          oldnewmap_lib_insert(fd, head->old, id, code);
        }
        continue;
      }
      const bool owned = BKE_undo_tabs_partial_decide(uid, id != nullptr) ==
                         UndoPartialDecision::Restore;
      if (owned) {
        bool metadata = false;
        UndoTreeRecalc tree;
        const int recalc = direct_link_id_restore_recalc(fd, &stored, id, true);
        const char *refusal = nullptr;
        if (id && !STREQ(stored.name, id->name)) {
          refusal = "name";
        }
        else if (id && stored.id_type() == ID_IM &&
                 ((recalc | id->recalc_after_undo_push) & ID_RECALC_SOURCE))
        {
          refusal = "image source";
        }
        const char *selection = nullptr;
        if (id && BKE_undo_tabs_partial_try_reuse(*id, stored, metadata, &tree, refusal, &selection))
        {
          if (tree.live) {
            tags.append({tree.live, undo_tree_recalc(fd, tree), tree.up_to});
          }
          if (metadata || recalc != int(id->recalc)) {
            tags.append({id, recalc, uint(stored.recalc_up_to_undo_push), selection});
          }
        }
        else {
          if (id && BKE_undo_tabs_mode_dependency(*id)) {
            return decline("mode replacement", uid);
          }
          if (!supported(stored) || (id && !supported(*id))) {
            return decline("unsupported changed owner", uid);
          }
          /* After a prior read the Scene can need restoring alongside a
           * rename. Allow an unoccupied destination, never name stealing
           * or a change to the Scene key used by graph extraction. */
          if (!id || !STREQ(id->name, stored.name)) {
            if (stored.id_type() == ID_SCE ||
                BKE_main_namemap_contain_name(main, nullptr, stored.id_type(), stored.name + 2))
            {
              return decline("scene identity or name conflict", uid);
            }
          }
          /* Check projections that require the complete reader BEFORE
           * direct-linking anything. Read unaligned DNA via memcpy. */
          const char *body = run.buf + cursor.pos;
          if (head->code == ID_ME) {
            Key *key;
            memcpy(&key, body + offsetof(Mesh, key), sizeof(key));
            if (key || (id && id_cast<Mesh *>(id)->key)) {
              return decline("shape key", uid);
            }
          }
          if (head->code == ID_OB) {
            decltype(Object::type) kind;
            memcpy(&kind, body + offsetof(Object, type), sizeof(kind));
            if (!ELEM(kind, OB_MESH, OB_EMPTY) || (id && id_cast<Object *>(id)->type != kind)) {
              return decline("object type", uid);
            }
          }
          /* read_libblock registers the final address after direct link. */
          if (id && !cursor.batch_lookup(uid)) {
            BKE_main_idmap_remove_id(fd->new_idmap_uid, id);
          }
          changes.append({&run, id, predecessor});
          continue;
        }
      }
      else if (id) {
        foreign.append(id);
      }
      if (id) {
        oldnewmap_lib_insert(fd, head->old, id, head->code);
      }
    }
    if (changes.size() + removed.size() > 2048 || changes.is_empty()) {
      return decline("size", 0);
    }
    /* Owned survivors already passed the complete outgoing link check.
     * Never leave a foreign owner or editor pointing into the retired set.
     * Its references need the regular rescue/UI remap in that case. */
    if (!removed.is_empty()) {
      Set<ID *> dropping;
      for (ID *id : removed) {
        dropping.add(id);
        if (bNodeTree *tree = bke::node_tree_from_id(id)) {
          dropping.add(&tree->id);
        }
      }
      for (ID *id : foreign) {
        bool valid = true;
        BKE_library_foreach_ID_link(
            nullptr,
            id,
            [&](LibraryIDLinkCallbackData *link) -> int {
              valid &= !dropping.contains(*link->id_pointer);
              return valid ? IDWALK_RET_NOP : IDWALK_RET_STOP_ITER;
            },
            nullptr,
            IDWALK_READONLY | IDWALK_INCLUDE_UI);
        if (!valid) {
          return decline("retained reference", id->session_uid);
        }
      }
    }
    return true;
  }

  bool stage(Main &incoming)
  {
    /* Direct-link private IDs only. No cache transfer or wrapper invalidation
     * until every read and validation has succeeded. A native run ends at
     * the next ID header (or DNA1), so no DATA outside this owner is read. */
    auto *cursor = UndoRunReader::get(fd->file);
    for (Change &item : changes) {
      cursor->chunk = item.run;
      cursor->pos = 0;
      BHeadN *head = get_bhead(fd);
      if (!head ||
          !read_libblock(fd,
                         &incoming,
                         &head->bhead,
                         ID_TAG_LOCAL,
                         {},
                         false,
                         &item.decoded,
                         &item.original) ||
          !item.decoded || incoming.is_read_invalid ||
          item.decoded->session_uid != item.run->id_session_uid)
      {
        return decline("native read", item.run->id_session_uid);
      }
      ID *id = item.decoded;
      if (item.original &&
          bool(bke::node_tree_from_id(item.original)) != bool(bke::node_tree_from_id(id)))
      {
        /* An editor may have a non-owning pointer into the old tree. */
        return decline("embedded tree change", id->session_uid);
      }
      if (id->id_type() == ID_SCE) {
        Scene &scene = *id_cast<Scene *>(id);
        const auto &layers = scene.view_layers;
        if (scene.set || !scene.master_collection || !layers.is_single() ||
            !STREQ(layers.first()->name, main.scenes.first()->view_layers.first()->name))
        {
          return decline("scene or layer", id->session_uid);
        }
      }
      if (id->id_type() == ID_OB && id_cast<Object *>(id)->mode != OB_MODE_OBJECT) {
        return decline("mode", id->session_uid);
      }
    }
    return true;
  }

  void publish(Main &incoming, Main &outgoing)
  {
    /* No retained pointer can follow a removal. The only exceptions to
     * the ordinary ID traversal are collection runtime parent lists, which
     * are rebuilt before we release outgoing. */
    for (ID *id : removed) {
      BKE_undo_tabs_partial_record(*id);
      BKE_main_namemap_remove_id(main, *id);
      BLI_remlink(which_libbase(&main, id->id_type()), id);
      BLI_addtail(which_libbase(&outgoing, id->id_type()), id);
    }
    for (const Change &item : changes) {
      if (ID *id = item.original) {
        if (!STREQ(id->name, item.decoded->name)) {
          BKE_main_namemap_remove_id(main, *id);
        }
        BLI_remlink(which_libbase(&main, id->id_type()), id);
        BLI_addtail(which_libbase(&outgoing, id->id_type()), id);
      }
    }
    /* Preserve the same caches as the complete reader, but register only
     * the owners being replaced. The regular swap keeps embedded addresses. */
    blo_cache_storage_init(fd, &outgoing);
    for (const Change &item : changes) {
      ID *id = item.decoded;
      BKE_undo_tabs_partial_record(*id);
      if (BKE_idtype_get_info_from_id(id)->foreach_cache) {
        BKE_idtype_id_foreach_cache(id, blo_cache_storage_entry_restore_in_new, fd->cache_storage);
      }
      const bool register_name = !item.original || !STREQ(id->name, item.original->name);
      if (ID *original = item.original) {
        read_libblock_undo_restore_at_old_address(fd, &incoming, id, original);
        if (original->id_type() == ID_SCE) {
          auto &a = id_cast<Scene *>(original)->view_layers;
          auto &b = id_cast<Scene *>(id)->view_layers;
          std::swap(*a.first(), *b.first());
          std::swap(a, b);
        }
      }
      if (register_name) {
        id = item.original ? item.original : id;
        char name[MAX_ID_NAME - 2];
        STRNCPY(name, id->name + 2);
        const bool renamed = BKE_main_namemap_get_unique_name(main, *id, name);
        BLI_assert(!renamed);
        UNUSED_VARS_NDEBUG(renamed);
      }
    }
    lib_link_all(fd, &incoming);
    BLO_readfile_id_runtime_data_free_all(incoming);
    bool trees = false;
    for (const Change &item : changes) {
      ID *id = item.original ? item.original : item.decoded;
      trees |= bke::node_tree_from_id(id) != nullptr;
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
    blo_cache_storage_old_bmain_clear(fd, &outgoing);
    main.need_preview_render_restart |= incoming.need_preview_render_restart;
    animrig::Slot::users_invalidate(main);
    BKE_main_collections_parent_relations_rebuild(&main);
    invalidate_collections(main);
    if (trees) {
      bke::node_tree_update_all_new(main);
    }
    for (const Change &item : changes) {
      ID *id = item.original ? item.original : item.decoded;
      id->tag &= ~ID_TAG_NEW;
    }
    BKE_collections_after_lib_link(&main);
    BKE_scene_set_background(&main, main.scenes.first());
    /* Final links are settled. The object-mode editor/graph restore
     * changes runtime tags and UI, neither is an ownership edge. */
    UndoProfile phase;
    BKE_undo_tabs_restore_users(&main, true);
    phase.mark("batch_users_owners");
  }
};
}  // namespace undo_batch

bool BLO_undo_read_batch(Main &main, MemFile &file, int direction, FunctionRef<void()> setup)
{
  BLO_memfile_expand(&file);
  Span<ID *> dense;
  const Span<ID *> ids = BKE_undo_tabs_batch_ids(dense);
  if (!main.scenes.is_single()) {
    return undo_batch::decline("scene count", 0);
  }
  if (!main.scenes.first()->view_layers.is_single() || main.scenes.first()->set) {
    return undo_batch::decline("live layers or scene set", 0);
  }
  if (ids.size() == 0 && dense.size() == 0) {
    return undo_batch::decline("no single-tab proof", 0);
  }
  if (main.relations || main.id_map || main.split_mains || main.no_resync) {
    return undo_batch::decline(main.relations   ? "Main relations" :
                               main.id_map      ? "Main ID map" :
                               main.split_mains ? "split Main" :
                                                  "resync forbidden",
                               0);
  }
  UndoProfile profile;
  BlendFileReadParams params{};
  params.undo_direction = direction;
  BlendFileReadReport reports{};
  FileData *fd = blo_filedata_from_memfile(&file, &params, &reports);
  if (!fd || !UndoRunReader::get(fd->file)) {
    if (fd) {
      blo_filedata_free(fd);
    }
    return undo_batch::decline("memfile cursor", 0);
  }
  Main *incoming = BKE_main_new(), *outgoing = BKE_main_new();
  BKE_main_init_from_reference(*incoming, main);
  fd->bmain = fd->fd_bmain = incoming;
  fd->old_bmain = outgoing;
  fd->new_idmap_uid = BKE_main_idmap_create(incoming, false, nullptr, MAIN_IDMAP_TYPE_UID);
  auto *cursor = UndoRunReader::get(fd->file);
  cursor->batch_ids = dense.data();
  cursor->batch_size = dense.size();
  undo_batch::Batch batch(main, fd);
  const bool planned = batch.plan(ids, file);
  profile.mark("batch_plan");
  /* Native DATA length/error handlers expect the current split even for
   * a file without libraries. Split only the empty staging Main. */
  blo_split_main(incoming);
  BKE_layer_collection_resync_forbid(*incoming);
  const bool ready = planned && batch.stage(*incoming);
  blo_join_main(incoming);
  profile.mark("batch_read");
  if (ready) {
    setup();
    UndoProfile publish;
    batch.publish(*incoming, *outgoing);
    publish.mark("batch_publish");
  }
  else {
    BKE_undo_tabs_batch_cancel();
  }
  BKE_layer_collection_resync_allow(*incoming);
  blo_filedata_free(fd);
  BKE_main_free(incoming);
  BKE_main_free(outgoing);
  return ready;
}
