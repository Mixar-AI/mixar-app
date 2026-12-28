/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "undo_tabs_finished_pose.hh"

/* Included inside blender after the live comparison and reader proofs. */
void BKE_undo_tabs_walk_restored_take(Main *main, UndoStep *us, Set<uint32_t> &&in_edit)
{
  BKE_undo_tabs_walk_restored_free(us);
  g_walk_restored.in_edit = std::move(in_edit);
  for (const Object &ob : main->objects) {
    if (ob.mode != OB_MODE_OBJECT) {
      g_walk_restored.modes.add_new(ob.id.session_uid, uint32_t(ob.mode));
    }
  }
  if (g_walk_restored.all.serial != 0 || !g_walk_restored.ids.is_empty() ||
      !g_walk_restored.in_edit.is_empty() || !g_walk_restored.modes.is_empty())
  {
    us->mixar_walk_restored = MEM_new<WalkRestored>(__func__, std::move(g_walk_restored));
  }
  g_walk_restored = WalkRestored{};
}

/* A saved ID cannot describe an unflushed edit mesh. Match the real modes
 * at both pushes and after handlers. Foreign objects are kept by definition,
 * but a restored ID reached from one still needs the same proof. */
static const auto &undo_step_modes(const UndoStep *step)
{
  static const Map<uint32_t, uint32_t> empty;
  const auto *info = step ? static_cast<const WalkRestored *>(step->mixar_walk_restored) : nullptr;
  return info ? info->modes : empty;
}

bool BKE_undo_tabs_step_edit(const UndoStep *step, const uint32_t uid)
{
  return (undo_step_modes(step).lookup_default(uid, 0) & OB_MODE_EDIT) != 0;
}

bool BKE_undo_tabs_mesh_pending(const Object &ob)
{
  const Mesh &mesh = *id_cast<const Mesh *>(ob.data);
  return ob.id.recalc_after_undo_push || mesh.id.recalc_after_undo_push ||
         (mesh.key && mesh.key->id.recalc_after_undo_push);
}

bool BKE_undo_tabs_mode_dependency(const ID &id)
{
  return g_partial.active && g_partial.reuse.mode_reload.contains(id.session_uid);
}

bool BKE_undo_tabs_mode_preserved(const ID &id)
{
  const auto &reuse = g_partial.reuse;
  return reuse.ready && !reuse.mode_blocked && BKE_undo_tabs_mode_dependency(id);
}

static bool mode_run_matches(UndoTabReuse &reuse, ID &id, const UndoTabReuse::Runs *pair)
{
  const uint32_t uid = id.session_uid;
  if (BKE_undo_tabs_partial_decide(uid, true) == UndoPartialDecision::Keep) {
    return true;
  }
  if (!reuse.ready || !reuse.can_reuse(id, g_partial.step_owners, g_partial.tab, true, true) ||
      BKE_undo_owner_map_lookup(reuse.live_map, uid) != g_partial.tab ||
      (id.id_type() == ID_IM &&
       ((id.recalc | id.recalc_up_to_undo_push | id.recalc_after_undo_push) & ID_RECALC_SOURCE)))
  {
    return false;
  }
  if (reuse.membership) {
    const auto &index = *reuse.membership;
    if (!undo_tabs_links_match(id, index)) {
      return false;
    }
  }
  if (!pair) {
    return true;
  }
  const auto *type = BKE_idtype_get_info_from_id(&id);
  if (!type || !pair->source || !pair->target || reuse.patches_object(uid) ||
      reuse.selected.contains(uid))
  {
    return false;
  }
  /* Include both directions of the reader's source reload test even
   * when the two image runs differ only in directional recalc tags. */
  if (id.id_type() == ID_IM) {
    for (const auto *chunk : {pair->source, pair->target}) {
      const char *body = undo_tabs::id_start(*chunk, id, type->struct_size);
      if (!body) {
        return false;
      }
      undo_tabs::EvaluationTags saved;
      saved.read(body);
      if ((saved.target_recalc | saved.target_tags) & ID_RECALC_SOURCE) {
        return false;
      }
    }
  }
  if (undo_tabs::same_except_tags(*pair->source, *pair->target, id, type->struct_size) &&
      undo_tabs::same_tail(*pair))
  {
    return true;
  }
  UndoTreeRecalc tags;
  bNodeTree *tree = bke::node_tree_from_id(&id);
  return tree && undo_tabs_same_tree(*pair, id, type->struct_size, *tree, tags);
}

/* The probe compares live DNA with the destination. A change since push
 * could have reversed a saved edit. Check the saved endpoints as well. */
static bool mode_endpoints_match(UndoTabReuse &reuse)
{
  Map<uint, const MemFileChunk *> source;
  for (ID *id : reuse.session_ids) {
    if (BKE_undo_tabs_partial_decide(id->session_uid, true) == UndoPartialDecision::Restore) {
      source.add_new(id->session_uid, nullptr);
    }
  }
  auto target = source;
  BLO_memfile_find_runs(*reuse.dictionary, source);
  BLO_memfile_find_runs(*reuse.to, target);
  for (ID *id : reuse.session_ids) {
    const uint32_t uid = id->session_uid;
    if (source.contains(uid)) {
      const UndoTabReuse::Runs pair{source.lookup(uid), target.lookup(uid)};
      if (!mode_run_matches(reuse, *id, &pair)) {
        return false;
      }
    }
  }
  return true;
}

void BKE_undo_tabs_verify_live(Main *main, const UndoStep *target, bContext *C)
{
  auto &reuse = g_partial.reuse;
  UndoProfile profile;
  undo_tabs_capture_live(main);
  profile.mark("capture_snapshot");
  if (C && CTX_data_scene(C) && CTX_data_scene(C)->id.session_uid == g_partial.tab) {
    reuse.context_layer = CTX_data_view_layer(C);
  }
  /* A split reader can still retain independent locals on a suffix miss.
   * Build complete indexes, never an aligned delta. No archive or linked
   * reference may use this exception, even at the same numeric address. */
  if (reuse.library_mismatch && !reuse.move_only && !reuse.to->pages &&
      !g_partial.probe.pages && !std::getenv("MIXAR_UNDO_REREAD_ALL"))
  {
    auto index = std::make_unique<UndoTabReuse::Membership>();
    if (index->a.build(g_partial.probe.chunks.first()) && index->b.build(reuse.to->chunks.first()) &&
        index->a.compatible(index->b))
    {
      reuse.membership = std::move(index);
      reuse.local_reader = true;
    }
  }
  profile.mark("capture_context_indexes");
  /* FileGlobal describes the active writer window. The per-tab reader keeps
   * the displayed window and resolves its layer in the live Scene. */
  static_assert(G_FLAG_ALL_READFILE == 0);
  if (C && reuse.ready && (reuse.aligned || reuse.membership) && !reuse.relocated &&
      !reuse.move_only && reuse.walk.sessions.is_empty() &&
      BKE_undo_tabs_partial_decide(g_partial.tab, true) == UndoPartialDecision::Restore)
  {
    bool single_tab = true;
    if (reuse.multi) {
      for (const Scene &scene : main->scenes) {
        if (scene.id.session_uid != g_partial.tab &&
            BKE_undo_tabs_partial_decide(scene.id.session_uid, true) == UndoPartialDecision::Restore)
        {
          single_tab = false;
          break;
        }
      }
    }
    if (single_tab && (!CTX_wm_window(C) || CTX_wm_window(C)->scene == CTX_data_scene(C))) {
      for (Scene &scene : main->scenes) {
        if (scene.id.session_uid != g_partial.tab ||
            CTX_data_scene(C) != &scene || scene.set || !scene.master_collection ||
            scene.id.override_library || ID_IS_LINKED(&scene.id))
        {
          continue;
        }
        for (ViewLayer &layer : scene.view_layers) {
          if (&layer == reuse.context_layer && BKE_view_layer_is_synced(layer)) {
            reuse.batch_scene = &scene;
            reuse.batch_layer = &layer;
          }
        }
      }
    }
  }
  const auto &before = undo_step_modes(g_partial.source);
  const auto &after = undo_step_modes(target);
  profile.mark("capture_layer_modes");
  if (reuse.walk.sessions.is_empty() && before.is_empty() && after.is_empty()) {
    return;
  }
  bool stable = reuse.ready;
  auto include = [&](ID *id) {
    if (id && reuse.mode_reload.add(id->session_uid)) {
      reuse.session_ids.append(id);
    }
  };

  for (ID *id : reuse.walk.sessions) {
    Object &ob = *id_cast<Object *>(id);

    include(id);
    include(ob.data);
    const uint32_t uid = id->session_uid;
    if (BKE_undo_tabs_partial_decide(uid, true) == UndoPartialDecision::Restore) {
      if (ob.type == OB_MESH && ob.data && (ob.mode & (OB_MODE_EDIT | OB_MODE_SCULPT))) {
        stable &= !BKE_undo_tabs_mesh_pending(ob);
      }
      if ((ob.mode & OB_MODE_SCULPT) && ob.runtime->sculpt_session) {
        const SculptSession &ss = *ob.runtime->sculpt_session;
        stable &= !ss.needs_flush_to_id && !ss.cache;
      }
      if ((ob.mode & OB_MODE_EDIT) && ob.data) {
        const char *dirty = BKE_object_data_editmode_flush_ptr_get(ob.data);
        stable &= !(dirty && *dirty);
      }
      stable &= before.lookup_default(uid, 0) == uint32_t(ob.mode) &&
                after.lookup_default(uid, 0) == uint32_t(ob.mode);
    }
  }
  /* Check exited or deleted sessions before following tool references.
   * A former edit object can still be another session's gravity target. */
  Set<uint32_t> exited;
  int finished = 0;
  for (const auto *modes : {&before, &after}) {
    for (const uint32_t uid : modes->keys()) {
      if (!reuse.mode_reload.contains(uid) &&
          BKE_undo_tabs_partial_decide(uid, false) == UndoPartialDecision::Restore)
      {
        if (undo_tabs_finished_pose(
                reuse, main->objects, uid, before.lookup_default(uid, 0), after.contains(uid)))
        {
          ++finished;
          continue;
        }
        stable = false;
        exited.add(uid);
      }
    }
  }
  if (!exited.is_empty()) {
    for (Object &ob : main->objects) {
      if (exited.contains(ob.id.session_uid)) {
        include(&ob.id);
        include(ob.data);
      }
    }
  }
  /* The roots are already in the reload set. Bound distinct additional
   * dependencies per restored session, independently of other tabs. */
  for (ID *root : reuse.walk.sessions) {
    if (!stable) {
      break;
    }
    Object &ob = *id_cast<Object *>(root);
    if (BKE_undo_tabs_partial_decide(root->session_uid, true) == UndoPartialDecision::Keep &&
        (!ob.data || BKE_undo_tabs_partial_decide(ob.data->session_uid, true) ==
                         UndoPartialDecision::Keep))
    {
      continue;
    }
    const uint32_t modes_live = uint32_t(ob.mode);
    Vector<ID *> pending;
    Set<ID *> visited;
    auto follow = [&](ID *id) {
      if (!id || visited.contains(id)) {
        return;
      }
      /* Brushes can point into the document despite being never-undo.
       * A shared subtree can also contain an explicit restore decision. */
      if (id != root && id != ob.data && id->id_type() != ID_BR && g_partial.restore.is_empty() &&
          BKE_undo_tabs_partial_decide(id->session_uid, true) == UndoPartialDecision::Keep)
      {
        return;
      }
      visited.add_new(id);
      pending.append(id);
      include(id);
    };
    follow(root);
    follow(ob.data);
    const int64_t roots = pending.size();
    /* Tool settings can own the canvas independently of material slots.
     * Brushes are never-undo IDs. Follow their texture and image inputs. */
    if (modes_live & (OB_MODE_ALL_PAINT | OB_MODE_PARTICLE_EDIT | OB_MODE_POSE)) {
      for (Scene &scene : main->scenes) {
        ToolSettings *tools = scene.toolsettings;
        if (!tools || scene.id.session_uid != g_partial.tab) {
          continue;
        }
        auto paint = [&](const Paint &p) {
          follow(reinterpret_cast<ID *>(p.palette));
          follow(reinterpret_cast<ID *>(p.brush));
        };
        if (modes_live & OB_MODE_TEXTURE_PAINT) {
          paint(tools->imapaint.paint);
          follow(reinterpret_cast<ID *>(tools->imapaint.stencil));
          follow(reinterpret_cast<ID *>(tools->imapaint.clone));
          follow(reinterpret_cast<ID *>(tools->imapaint.canvas));
        }
        if ((modes_live & OB_MODE_SCULPT) && tools->sculpt) {
          paint(tools->sculpt->paint);
          follow(reinterpret_cast<ID *>(tools->sculpt->gravity_object));
          follow(reinterpret_cast<ID *>(tools->paint_mode.canvas_image));
        }
        auto optional_paint = [&](uint32_t bit, const auto *settings) {
          if ((modes_live & bit) && settings) {
            paint(settings->paint);
          }
        };
        optional_paint(OB_MODE_VERTEX_PAINT, tools->vpaint);
        optional_paint(OB_MODE_WEIGHT_PAINT, tools->wpaint);
        optional_paint(OB_MODE_SCULPT_CURVES, tools->curves_sculpt);
        optional_paint(OB_MODE_PAINT_GREASE_PENCIL, tools->gp_paint);
        optional_paint(OB_MODE_VERTEX_GREASE_PENCIL, tools->gp_vertexpaint);
        optional_paint(OB_MODE_SCULPT_GREASE_PENCIL, tools->gp_sculptpaint);
        optional_paint(OB_MODE_WEIGHT_GREASE_PENCIL, tools->gp_weightpaint);
        if (modes_live & OB_MODE_ALL_PAINT_GPENCIL) {
          follow(reinterpret_cast<ID *>(tools->gp_sculpt.guide.reference_object));
        }
        if (modes_live & OB_MODE_PARTICLE_EDIT) {
          follow(reinterpret_cast<ID *>(tools->particle.shape_object));
        }
        if (modes_live & OB_MODE_POSE) {
          follow(reinterpret_cast<ID *>(tools->anim_mirror_object));
          follow(reinterpret_cast<ID *>(tools->anim_relative_object));
        }
      }
    }
    for (int64_t i = 0; i < pending.size() && stable; ++i) {
      ID &id = *pending[i];
      BKE_library_foreach_ID_link(
          nullptr,
          &id,
          [&](LibraryIDLinkCallbackData *link) {
            if (!(link->cb_flag & (IDWALK_CB_EMBEDDED | IDWALK_CB_LOOPBACK))) {
              follow(*link->id_pointer);
            }
            if (pending.size() - roots > 2048) {
              stable = false;
              return IDWALK_RET_STOP_ITER;
            }
            return IDWALK_RET_NOP;
          },
          nullptr,
          IDWALK_READONLY);
      stable = stable && mode_run_matches(reuse, id, reuse.changed.lookup_ptr(id.session_uid));
    }
    if (UndoProfile::enabled()) {
      std::fprintf(
          stderr, "UNDO_PROFILE mode_links=%lld\n", static_cast<long long>(pending.size() - roots));
    }
  }
  stable = stable && mode_endpoints_match(reuse);
  reuse.session_ids = {};
  if (UndoProfile::enabled()) {
    std::fprintf(stderr,
                 "UNDO_PROFILE mode_live=%lld mode_before=%lld mode_after=%lld "
                 "mode_exited=%lld mode_finished=%d mode_blocked=%d\n",
                 static_cast<long long>(reuse.walk.sessions.size()),
                 static_cast<long long>(before.size()), static_cast<long long>(after.size()),
                 static_cast<long long>(exited.size()), finished, int(!stable));
  }
  if (!stable) {
    reuse.mode_blocked = true;
    if (reuse.ready) {
      reuse.declined = "mode session";
    }
  }
}
