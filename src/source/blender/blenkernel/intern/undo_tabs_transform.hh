/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "undo_tabs_translation.hh"
#include "undo_tabs_selection.hh"
#include "undo_tabs_properties.hh"
#include "undo_tabs_render.hh"
#include "undo_tabs_layers.hh"
#include "undo_tabs_values.hh"
#include "undo_tabs_structure.hh"
#include "undo_tabs_slots.hh"
#include "undo_tabs_plan.hh"

namespace blender::undo_tabs {
static const char *plan_translation(Main &main, UndoTabReuse &reuse, TransformPlan &plan)
{
  if (!reuse.ready || reuse.mode_blocked || (reuse.membership && !reuse.relocated)) {
    return reuse.ready && reuse.mode_blocked ? "mode session" : reuse.declined;
  }
  if (!g_partial.restore.is_empty() && !(reuse.multi && reuse.aligned)) {
    return "shared restore";
  }
  for (Scene &candidate : main.scenes) {
    if (reuse.multi && candidate.id.session_uid != g_partial.tab &&
        reuse.restores(candidate.id.session_uid, g_partial.tab))
    {
      return "multiple scene restore";
    }
    if (candidate.id.session_uid == g_partial.tab) {
      plan.scene = &candidate;
    }
  }
  if (!plan.scene) {
    return "missing tab scene";
  }
  Scene &scene = *plan.scene;
  if (!scene.master_collection || scene.set || ID_IS_LINKED(&scene.id) ||
      scene.id.override_library)
  {
    return "scene ownership";
  }
  bool pending = false;
  if (const char *why = graph_check(main, scene, reuse.context_layer, pending)) {
    return why;
  }
  const auto *first = reuse.from->chunks.first();
  while (first && first->id_session_uid != scene.id.session_uid) {
    first = Cursor::next(first);
  }
  const char *saved = first ? dna_start(*first, scene) : nullptr;
  if (!saved) {
    return "scene header";
  }
  const size_t header = size_t(saved - first->buf);
  int64_t verified = 0;
  bool edit = false;
  plan.kept = reuse.walk.untouched;
  for (const auto [uid, id] : reuse.walk.candidates()) {
    if (!reuse.restores(uid, g_partial.tab)) {
      continue;
    }
    const auto *runs = reuse.changed.lookup_ptr(uid);
    if (!runs) {
      ++plan.kept;
      continue;
    }
    if (id->session_uid != uid || ID_IS_LINKED(id)) {
      return "changed owner";
    }
    ++verified;
    const auto *a = runs->source;
    const auto *b = runs->target;
    const IDTypeInfo *info = BKE_idtype_get_info_from_id(id);
    if (!info) {
      return "unknown ID";
    }
    const size_t size = info->struct_size;
    const char *x = id_start(*a, *id, size);
    const char *y = id_start(*b, *id, size, reuse.relocated ? Cursor::address(b) : 0);
    if (!x || !y || size_t(x - a->buf) != header || size_t(y - b->buf) != header) {
      return plan.properties.fail(*id, "ID address or header");
    }
    /* The override operation list and its reference belong to the native reader.
     * Only directional recalc bookkeeping may differ on an unchanged override. */
    if (id->override_library || ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id)) {
      if (!same_except_tags(*a, *b, *id, size) || !same_tail(*runs)) {
        return "library override";
      }
      plan.track_recalc(*id, y);
      continue;
    }
    Bindings::DirectKeys keys(bindings, reuse.projected.contains(uid) ? uid : 0);
    /* A matched Scene has no property, layer or render patch. Keep its
     * directional words without decoding and replacing private storage. */
    if (id == &scene.id && same_except_tags(*a, *b, *id, size) && same_tail(*runs)) {
      plan.scene_run = true;
      plan.selection.read(y);
      ++plan.kept;
      continue;
    }
    if (reuse.patches_object(uid)) {
      Translation move;
      move.object = id_cast<Object *>(id);
      move.target = y;
      move.transform = !reuse.relocated || reuse.transforms.contains(uid);
      move.selection = reuse.relocated && reuse.selected.contains(uid);
      move.read(y);
      plan.moves.append(move);
      edit = true;
      continue;
    }
    if (reuse.relocated || reuse.witnessed.contains(uid) ||
        (id->id_type() == ID_GR && same_except_tags(*a, *b, *id, size) && same_tail(*runs)))
    {
      if (reuse.relocated && id == &scene.id) {
        plan.scene_run = true;
        plan.selection.read(y);
        plan.selection.toggle = std::move(reuse.toggles);
        if (reuse.active_base) {
          plan.selection.active.append({scene.view_layers.first(), reuse.active_base});
        }
        ++plan.kept;
        continue;
      }
      plan.track_recalc(*id, y);
      continue;
    }
    /* A local data rename can reorder Main even with identical links.
     * Require exact equality of all DATA and both header fragments. */
    constexpr size_t name_at = offsetof(ID, name);
    constexpr size_t name_end = name_at + sizeof(ID::name);
    static_assert(name_end <= recalc_begin);
    if (ELEM(id->id_type(), ID_ME, ID_MA, ID_GR) &&
        memcmp(x + name_at, y + name_at, sizeof(ID::name)) &&
        a->size == b->size && !memcmp(a->buf, b->buf, header + name_at) &&
        !memcmp(x + name_end, y + name_end, recalc_begin - name_end) &&
        !memcmp(x + recalc_end, y + recalc_end, a->size - header - recalc_end) &&
        same_tail(*runs) && plan.stage_name(main, *id, y))
    {
      plan.track_recalc(*id, y, false);
      edit = true;
      continue;
    }
    StrippedRun left, right;
    UndoTabReuse::Runs clean{a, b};
    bool property_edit = false;
    const bool slots = SlotPatch::changed(*id, x, y);
    if (slots || id->properties || id->system_properties || id == &scene.id ||
        memcmp(x + offsetof(ID, properties), y + offsetof(ID, properties), sizeof(void *)) ||
        memcmp(x + offsetof(ID, system_properties),
               y + offsetof(ID, system_properties),
               sizeof(void *)))
    {
      const auto ac = run_chunks(a), bc = run_chunks(b);
      const IdStream sa(ac), sb(bc);
      PropertySlice before(sa, header), after(sb, header);
      if (!before.locate(x, size) || !after.locate(y, size)) {
        return plan.properties.fail(
            *id, "property block layout: " + (after.error.empty() ? before.error : after.error));
      }
      bool layer_edit = false;
      if (id == &scene.id) {
        if (const char *why = plan_layers(
                scene, before, after, left, right, plan.properties, layer_edit))
        {
          return why;
        }
      }
      if (slots ? !plan.slots.strip(*id, x, y, before, after, left, right) :
                  !strip_pair(before, after, size, left, right))
      {
        return plan.properties.fail(*id, "non-property DATA length");
      }
      const bool restore = !before.equals(after);
      if (before.has_links || after.has_links) {
        PropertyPatch prior(id);
        if (const char *why = plan.properties.read(*id, before, prior)) {
          return why;
        }
      }
      if (restore) {
        if (const char *why = plan.properties.stage(*id, before, after)) {
          return why;
        }
      }
      property_edit = restore || layer_edit;
      edit |= property_edit;
      clean = {left.link(), right.link()};
    }
    runs = &clean;
    if (id == &scene.id) {
      auto &remapped = plan.scene_data;
      char *masked = left.head.data() + header;
      if (!reuse.projected.contains(uid) &&
          (property_edit ||
           memcmp(x + offsetof(Scene, r), y + offsetof(Scene, r), sizeof(RenderData))) &&
          project_owned(*id, clean, size, reuse.walk.entries.size(), remapped, nullptr))
      {
        clean = remapped.pair(uid);
        masked = remapped.live.data() + header;
        x = masked;
        y = remapped.saved.data() + header;
      }
      Bindings::DirectKeys direct(bindings, remapped.live.empty() ? bindings.direct_uid : uid);
      if (!plan.render.prepare(x, y, masked, plan.reason)) {
        return plan.reason.c_str();
      }
      edit |= plan.render.changed;
      int type = 0;
      int64_t offset = -1;
      if (const char *why = prove_selection(scene, *runs, plan.selection, &type, &offset);
          why && !same_scene_data(
                     scene, *runs, int(header), plan.selection, reuse.walk.entries.size()))
      {
        return plan.properties.fail(
            *id, offset < 0 ? why : field_name(type, offset) + " (" + why + ")");
      }
      plan.scene_run = true;
      edit |= plan.selection.changed();
      ++plan.kept;
      continue;
    }
    if (id->id_type() != ID_OB) {
      /* Resized property subtrees prevent whole-run pairing. Recheck
       * private allocations after proving those subtrees independently. */
      UndoTabReuse::Projection collection;
      if (property_edit && id->id_type() == ID_GR && !reuse.projected.contains(uid) &&
          project_owned(*id, clean, size, 0, collection, nullptr))
      {
        clean = collection.pair(uid);
      }
      Bindings::DirectKeys direct(bindings, collection.live.empty() ? bindings.direct_uid : uid);
      /* Evaluation between pushes can clear recalc bits without changing
       * content. Replay the same directional tags as direct_link_id_restore_recalc. */
      if (!same_except_tags(*runs->source, *runs->target, *id, info->struct_size) ||
          !same_tail(*runs))
      {
        if (!plan.values.stage(*id, *runs, header, &reuse)) {
          return plan.properties.fail(*id, data_difference(*runs, header));
        }
      }
      plan.track_recalc(*id, y, !slots);
      continue;
    }
    Object &object = *id_cast<Object *>(id);
    Translation move;
    size_t bad = SIZE_MAX;
    MemFileChunk oa = *runs->source, ob = *runs->target;
    const size_t end = header + sizeof(Object);
    const bool extra = oa.size != ob.size || memcmp(oa.buf + end, ob.buf + end, oa.size - end);
    oa.size = ob.size = end;
    std::vector<char> scratch;
    if (!plan.structure.prepare(main, object, *runs, header, plan.properties, ob, scratch) ||
        !plan.prove_move(oa, ob, object, move, bad, reuse.context_layer))
    {
      return plan.properties.fail(
          *id,
          bad == SIZE_MAX ?
              data_difference(*runs, header) :
              field_name(DNA_struct_find_index_without_alias(DNA_sdna_current_get(), "Object"),
                         bad));
    }
    move.target = y;
    if (move.rename) {
      if (!plan.stage_name(main, *id, y)) {
        return "ambiguous object rename";
      }
      edit = true;
    }
    if (plan.structure.stack_owner != &object && (extra || !same_tail(*runs)) &&
        !plan.values.stage(*id, *runs, header))
    {
      return plan.properties.fail(*id, data_difference(*runs, header));
    }
    if (move.visibility) {
      plan.visibility.add(&object);
    }
    if (slots || plan.structure.child == &object || plan.structure.stack_owner == &object) {
      edit = true;
    }
    else if (!move.transform && !move.selection && !move.rays && !move.visibility && !move.rename)
    {
      ++plan.kept;
    }
    edit |= move.transform || move.rays || move.visibility;
    plan.moves.append(move);
  }
  for (const auto &change : plan.selection.restrictions) {
    if (!validate_restriction(change, plan.visibility)) {
      return "base restriction without object";
    }
  }
  if (verified != reuse.changed.size()) {
    return "missing live ID";
  }
  if (pending && (!plan.stable_rows() || !plan.values.positions.empty() ||
                  !reuse.walk.sessions.is_empty()))
  {
    return "graph pending";
  }
  if (reuse.multi && (plan.structure.changed() || plan.rename || plan.slots.size ||
                      plan.values.reordered || !plan.visibility.is_empty())) {
    return "tab structure";
  }
  if (plan.slots.size && !plan.slots.validate(main, plan.properties)) {
    return "material slot users";
  }
  plan.cursor_only = !edit && plan.values.writes.empty() && plan.values.positions.empty() &&
                     plan.stable_rows() && plan.selection_unchanged(reuse.context_layer);
  if (plan.cursor_only && plan.reload_image()) {
    return "image source";
  }
  if (plan.values.reordered || plan.slots.size) {
    for (const char *key : {"materials", "material_slots", "active_material"}) {
      plan.properties.schema.try_emplace(key, "material slots");
    }
  }
  return plan.properties.validate(main, *reuse.to);
}
}  // namespace blender::undo_tabs

namespace blender {
#include "undo_tabs_deferred.hh"
#include "undo_tabs_restore_tags.hh"

bool BKE_undo_tabs_try_translation(Main *bmain, UndoStep *target, const bool is_undo,
                                   bool *r_stable_rows = nullptr, bool *r_cursor_only = nullptr)
{
  undo_tabs::TransformPlan plan;
  auto &reuse = g_partial.reuse;
  target->mixar_declined = reuse.color_changed ? "working color space" :
                                               undo_tabs::plan_translation(*bmain, reuse, plan);
  if (target->mixar_declined && reuse.move_only) {
    reuse.declined = reuse.move_only;
    reuse.ready = false;
  }
  if (target->mixar_declined && reuse.ready && !reuse.membership) {
    /* Aligned scalar walks do not pay for the index. On refusal consume
     * the packed projection, without revisiting scattered ID bodies. */
    reuse.start_batch_index();
    for (const auto [uid, id] : reuse.walk.entries) {
      reuse.index_live(uid, id);
    }
  }
  /* A failed decode has no new source serial and cannot advance the chain. */
  auto &bindings = undo_tabs::bindings;
  bindings.retain(reuse.witnessed, reuse.leaf_only, reuse.relocated_moves);
  if (target->mixar_declined) {
    undo_tabs_finish_reader_tags(reuse, g_partial.tab);
    reuse.library_ids = {};
    reuse.walk = {};
    STRNCPY_UTF8(target->mixar_detail, target->mixar_declined);
    target->mixar_declined = target->mixar_detail;
    bindings.start_reader();
    bindings.scene = g_partial.tab;
    return false;
  }
  if (r_stable_rows) {
    *r_stable_rows = plan.stable_rows();
    reuse.prepare_user_inventory(*r_stable_rows);
  }
  if (r_cursor_only) {
    *r_cursor_only = plan.cursor_only;
  }
  auto finish = [&] {
    undo_tabs::restore_library_tags(*bmain, reuse.walk, is_undo, plan.cursor_only);
    reuse.library_ids = {};
    reuse.walk = {};
    reuse.reused = plan.kept;
    target->mixar_last_translation = true;
    BKE_undo_tabs_partial_decoded(target, true);
    return true;
  };
  if (plan.cursor_only) {
    plan.advance(reuse);
    return finish();
  }
  Set<ID *> property_ids;
  for (const auto &patch : plan.properties.patches) {
    property_ids.add(patch->id);
  }
  /* All proofs precede publication. Retire old trees after tagging. */
  plan.slots.publish();
  ID *last_owner = nullptr;
  for (const auto &patch : plan.properties.patches) {
    patch->publish(patch->id != last_owner);
    if (patch->numbers.empty()) {
      last_owner = patch->id;
    }
  }
  if (plan.rename) {
    BKE_id_rename(*bmain, *plan.rename, plan.name);
    /* Match the writer's trailing bytes as well as the visible name. */
    const size_t n = strlen(plan.name) + 1;
    memcpy(plan.rename->name + 2 + n, plan.name + n, sizeof(ID::name) - 2 - n);
  }
  plan.render.apply(*plan.scene);
  bool sync_bases = plan.selection.changed();
  for (const auto &move : plan.moves) {
    undo_tabs::apply_translation(move);
    sync_bases |= move.selection;
  }
  plan.selection.apply();
  if (sync_bases) {
    /* As in setup_app_data, derive object base flags from the final layers. */
    BKE_scene_set_background(bmain, plan.scene);
  }
  plan.sync_displayed(reuse.context_layer, sync_bases);
  plan.values.publish(*bmain);
  plan.structure.publish();
  if (plan.structure.changed() || plan.slots.size) {
    DEG_relations_tag_update(bmain);
  }
  if (plan.structure.changed() || plan.slots.size || plan.values.reordered || plan.rename) {
    /* Ownership can be equal while its ordered link projection changed. */
    BKE_undo_tabs_live_owners_note(bmain);
  }
  if (!plan.visibility.is_empty()) {
    /* Cached collection bases include object restrictions. Base identities
     * are unchanged, so their hash tables and arrays are still valid. */
    BKE_main_collections_object_cache_free(bmain);
    DEG_relations_tag_update(bmain);
  }
  auto tag = [&](ID &id,
                 const undo_tabs::EvaluationTags &tags,
                 unsigned int flags,
                 bool tags_only = false) {
    if (property_ids.contains(&id) || (plan.render.changed && id.id_type() == ID_SCE)) {
      flags |= id.recalc_after_undo_push;
      flags |= ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS;
    }
    if (plan.slots.size && (&id == &plan.slots.mesh->id || &id == &plan.slots.object->id)) {
      flags |= ID_RECALC_SYNC_TO_EVAL | ID_RECALC_GEOMETRY | ID_RECALC_SHADING;
    }
    if (plan.values.owners.contains(&id) || property_ids.contains(&id) || &id == plan.rename) {
      flags |= BKE_undo_tabs_restore_flags(id);
      if (id.id_type() == ID_KE) {
        BKE_undo_tabs_tag_key_owner(bmain, id);
      }
    }
    flags |= tags.target_recalc | id.recalc | id.recalc_after_undo_push |
             (is_undo ? id.recalc_up_to_undo_push : tags.target_tags);
    id.recalc_up_to_undo_push = tags.target_tags;
    if (flags) {
      if (&id != &plan.scene->id || !plan.tag_selection(*bmain, flags, reuse.context_layer)) {
        DEG_id_tag_update_ex(bmain, &id, flags);
      }
      id.recalc_after_undo_push = 0;
    }
    if (!tags_only) {
      g_walk_restored.record(id.session_uid, {target->mixar_serial, g_partial.tab, id.name});
    }
  };
  for (const auto &move : plan.moves) {
    unsigned int flags = move.transform ? (ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL) : 0;
    if (move.object == plan.structure.child || move.object == plan.structure.stack_owner) {
      flags |= ID_RECALC_TRANSFORM | ID_RECALC_GEOMETRY | ID_RECALC_SYNC_TO_EVAL;
    }
    if (move.rays || move.visibility) {
      flags |= ID_RECALC_SYNC_TO_EVAL | ID_RECALC_SHADING | ID_RECALC_BASE_FLAGS;
    }
    if (move.selection) {
      flags |= ID_RECALC_SELECT | ID_RECALC_SYNC_TO_EVAL;
    }
    tag(move.object->id, move, flags);
  }
  for (const auto &item : plan.recalc) {
    /* Relocation leaves these values and their previous attribution intact. */
    tag(*item.id, item, item.id->recalc_after_undo_push, reuse.relocated);
  }
  for (const auto &tree : plan.values.trees) {
    tag(tree.tree->id, tree, BKE_undo_tabs_restore_flags(tree.tree->id), true);
  }
  for (const auto &item : reuse.embedded_tags) {
    tag(*item.id, {item.up_to, item.recalc}, item.id->recalc_after_undo_push, true);
  }
  if (plan.selection.tag_master) {
    ID &master = plan.scene->master_collection->id;
    tag(master,
        plan.selection.master,
        master.recalc_after_undo_push | ID_RECALC_SYNC_TO_EVAL,
        true);
  }
  if (plan.scene_run) {
    tag(plan.scene->id, plan.selection, plan.scene_flags());
  }
  return finish();
}

}  // namespace blender
