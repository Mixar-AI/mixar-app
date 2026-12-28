/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private implementation of undo_tabs_partial.cc. */

#include "undo_tabs_changes.hh"
#include "undo_tabs_membership.hh"

namespace blender {

#include "undo_tabs_shared_history.hh"

static void note_conflict(Map<uint32_t, std::string> &conflicts, const uint32_t uid, const std::string &name)
{
  conflicts.add(uid, name);
}

static bool partial_validate(Main *bmain,
                             const UndoStack *ustack,
                             const uint32_t tab_uid,
                             const UndoStep *target,
                             const UndoOwnerMap *live,
                             Set<uint32_t> *r_keep,
                             Set<uint32_t> *r_restore,
                             std::string *r_reason,
                             const UndoOwnerMap **r_partition = nullptr,
                             std::unique_ptr<SharedMembership> *r_membership = nullptr)
{
  const UndoOwnerMap *step_owners = target ? target->mixar_owners : nullptr;
  /* A memfile step written while per-tab undo was off carries no owner map.
   * Without it the reader cannot tell what the tab owned THEN: a datablock the
   * tab had at the step and deleted since would be skipped as "not this tab's"
   * and silently never come back (review 2026-10-01, R5). Fails closed. */
  if (step_owners == nullptr) {
    if (r_reason) {
      *r_reason = RPT_(
          "that step was recorded while per-tab undo was off (Edit > Undo Whole Document walks "
          "every tab)");
    }
    return false;
  }
  /* The tab itself did not exist at the step: the walk would free its own Scene
   * (the reader drops what the walked tab made after the step). A tab never
   * deletes itself by undo; closing a tab is the drawer's. */
  if (!step_owners->owner.contains(tab_uid)) {
    if (r_reason) {
      *r_reason = RPT_(
          "this tab did not exist yet at that step (Edit > Undo Whole Document walks every tab)");
    }
    return false;
  }
  /* Equal partitions mean all owned IDs are still present and
   * none changed hands. Shared IDs still require the author check. */
  const bool same = undo_tabs_same_partition(live, step_owners);
  if (r_partition) {
    *r_partition = same ? live : step_owners;
  }
  if (same && live->shared_name.is_empty()) {
    return true;
  }
  /* With just this scene at both ends, only a share followed by a deletion
   * could need the history comparator. Ownership was rebuilt after handlers. */
  if (live->single_scene == tab_uid && step_owners->single_scene == tab_uid) {
    const UndoStep *later = target->next;
    while (later && (!later->mixar_owners || later->mixar_owners->shared_by.is_empty())) {
      later = later->next;
    }
    if (!later) {
      return true;
    }
  }
  /* The conflicts: local datablocks this tab reaches that another tab reaches
   * too, now or at the step (what two OTHER tabs share is none of this tab's
   * business; review 2026-09-30, finding 1). */
  Map<uint32_t, std::string> conflicts;
  conflicts.reserve(std::max(live->shared_name.size(), step_owners->shared_name.size()));
  for (const UndoOwnerMap *map : {live, step_owners}) {
    for (const auto item : map->shared_name.items()) {
      const Vector<uint32_t> *tabs = map->shared_by.lookup_ptr(item.key);
      if (tabs != nullptr && tabs->contains(tab_uid)) {
        note_conflict(conflicts, item.key, item.value);
      }
    }
    if (same) {
      break;
    }
  }
  const IdChanges *cached = nullptr;
  if (same) {
    if (conflicts.is_empty()) {
      return true;
    }
    cached = partition_changes(ustack, conflicts.size(), [&](uint32_t uid, const std::string &name) {
      const auto *label = conflicts.lookup_ptr(uid);
      const auto *type = live->shared_type.lookup_ptr(uid);
      return label && type && *type == GS(name.c_str()) && *label == name.c_str() + 2;
    });
  }
  /* Datablocks that changed hands since the step:
   * - one another tab reaches now that this tab reached at the step but no longer
   *   does (this tab gave it away): decided like a shared one (the author rule):
   *   taking back the unlink re-links it into this tab's collection, and the
   *   datablock itself is kept unless only this tab changed it since (the
   *   invariant test, 2026-10-02: it was restored over two other tabs' changes);
   * - one this tab reaches now that only other tabs reached at the step (it came
   *   from another tab): refused. Restoring this tab would drop it from the only
   *   tab that has it, the other having given it away. */
  Map<uint32_t, ID *> live_ids;
  std::string moved;
  int moved_count = 0;
  if (!cached) {
    live_ids.reserve(same ? conflicts.size() : live->owner.size());
    auto tabs_of = [&](const UndoOwnerMap *map, const uint32_t uid) -> Vector<uint32_t> {
      const uint32_t owner = BKE_undo_owner_map_lookup(map, uid);
      if (owner == UNDO_TAB_SHARED) {
        const Vector<uint32_t> *tabs = map->shared_by.lookup_ptr(uid);
        return tabs ? *tabs : Vector<uint32_t>();
      }
      if (ELEM(owner, UNDO_TAB_DOCUMENT, UNDO_TAB_LANE)) {
        return {};
      }
      return {owner};
    };
    ID *id = nullptr;
    FOREACH_MAIN_ID_BEGIN (bmain, id) {
      if (same) {
        if (conflicts.contains(id->session_uid)) {
          live_ids.add(id->session_uid, id);
        }
        continue;
      }
      live_ids.add(id->session_uid, id);
      const uint32_t old_owner = BKE_undo_owner_map_lookup(step_owners, id->session_uid);
      /* A shared destination has at least two owners. If this tab
       * entered or left a local shared set, the conflict is already
       * recorded above. Linked IDs have no local shared-name entry. */
      if (old_owner == BKE_undo_owner_map_lookup(live, id->session_uid) &&
          (old_owner != UNDO_TAB_SHARED || conflicts.contains(id->session_uid)))
      {
        continue;
      }
      const Vector<uint32_t> then = tabs_of(step_owners, id->session_uid);
      const Vector<uint32_t> now = tabs_of(live, id->session_uid);
      const bool tab_then = then.contains(tab_uid), tab_now = now.contains(tab_uid);
      if (tab_then && !tab_now && !now.is_empty()) {
        /* Given away: the author rule below decides (kept when this tab did not
         * change it since, restored when only this tab did: a tab that recoloured
         * a material and deleted its object, whose orphan mesh another tab's image
         * now claims, took the recolour back on its undo). */
        note_conflict(conflicts, id->session_uid, std::string(id->name + 2));
      }
      else if (tab_now && !tab_then && !then.is_empty()) {
        bool still_there = false;
        for (const uint32_t t : then) {
          still_there |= now.contains(t);
        }
        /* Another tab reaches it now too (it passed through a third tab, which still
         * has it): restoring this tab cannot take it from the only tab that has it. */
        still_there |= now.size() > 1;
        if (still_there) {
          /* Linked in from a tab that still has it (Engine Mode's Link Objects to
           * Scene, an outliner drag): shared, not moved. The author rule decides
           * (the Engine Mode GUI pass, 2026-10-02: the receiving tab could not
           * take its own link back). */
          note_conflict(conflicts, id->session_uid, std::string(id->name + 2));
        }
        else if (moved_count++ < 8) {
          moved += (moved.empty() ? "" : ", ") + std::string(id->name + 2);
        }
      }
    }
    FOREACH_MAIN_ID_END;
  }
  if (moved_count > 0) {
    if (r_reason) {
      *r_reason = fmt::format(fmt::runtime(RPT_("moved between tabs since that step: {names} "
                                                "(Edit > Undo Whole Document walks every tab)")),
                              fmt::arg("names", moved));
    }
    return false;
  }
  /* This tab's own datablock at the step, gone now, that another tab reached in
   * between (this tab shared it, a step filed under the receiving tab): when
   * another tab changed it since (deleted it there), restoring this tab would
   * take back that tab's delete (the invariant test, seed 10013: a tab's undo past
   * its share brought back the object the receiving tab had deleted). */
  if (!same && g_memfile_get != nullptr) {
    Map<uint32_t, ID *> lost;
    Map<uint32_t, std::string> lost_names;
    const int target_index = step_index(ustack, target);
    /* Only later steps with shared IDs can witness a foreign deletion. */
    Vector<const UndoOwnerMap *> later_shared;
    for (const UndoStep *us = target->next; us; us = us->next) {
      if (us->mixar_owners && !us->mixar_owners->shared_by.is_empty()) {
        later_shared.append(us->mixar_owners);
      }
    }
    for (const auto item : step_owners->owner.items()) {
      if (item.value != tab_uid || live_ids.contains(item.key)) {
        continue;
      }
      for (const UndoOwnerMap *later : later_shared) {
        const Vector<uint32_t> *tabs = later->shared_by.lookup_ptr(item.key);
        if (tabs != nullptr && tabs->size() > 1) {
          lost.add(item.key, nullptr);
          const std::string *name = later->shared_name.lookup_ptr(item.key);
          lost_names.add(item.key, name ? *name : std::to_string(item.key));
          break;
        }
      }
    }
    if (!lost.is_empty()) {
      const IdChanges changes = collect_id_changes(ustack, lost);
      const int lo = std::min(target_index,
                              step_index(ustack, BKE_undosys_tab_cursor(const_cast<UndoStack *>(ustack), tab_uid)));
      std::string deleted;
      for (const auto item : lost.items()) {
        const Vector<IdChange> *ch = changes.lookup_ptr(item.key);
        bool foreign = false;
        for (const IdChange &c : (ch ? *ch : Vector<IdChange>())) {
          foreign |= c.index > lo && c.author != tab_uid;
        }
        if (foreign) {
          deleted += (deleted.empty() ? "" : ", ") + lost_names.lookup(item.key);
        }
      }
      if (!deleted.empty()) {
        if (r_reason) {
          *r_reason = fmt::format(
              fmt::runtime(RPT_("shared with another tab since that step and deleted there: "
                                "{names} (Edit > Undo Whole Document walks every tab)")),
              fmt::arg("names", deleted));
        }
        return false;
      }
    }
  }
  if (conflicts.is_empty()) {
    return true;
  }
  if (g_memfile_get == nullptr) {
    if (r_reason) {
      *r_reason = RPT_("shared with another tab (Edit > Undo Whole Document walks every tab)");
    }
    return false;
  }
  const MemFile *file = g_memfile_get(target);
  if (!file) {
    if (r_reason) {
      *r_reason = RPT_("could not open the undo step");
    }
    return false;
  }
  IdChanges scratch;
  const IdChanges &changes = [&]() -> const IdChanges & {
    if (cached) {
      return *cached;
    }
    Map<uint32_t, ID *> watched;
    for (const auto item : conflicts.items()) {
      watched.add(item.key, live_ids.lookup_default(item.key, nullptr));
    }
    return shared_changes(ustack, watched, scratch);
  }();
  Set<uint32_t> presence;
  const auto &at_target = shared_presence(
      changes, target->mixar_serial, presence, [&](Set<uint32_t> &found) {
        for (const MemFileChunk &chunk : file->chunks) {
          if (conflicts.contains(chunk.id_session_uid)) {
            found.add(chunk.id_session_uid);
            if (found.size() == conflicts.size()) {
              break;
            }
          }
        }
      });
  /* A partition hit proves live presence, never a pointer for removal.
   * Resolve actual slots whenever the file omits a watched ID. */
  if (cached && at_target.size() != conflicts.size()) {
    ID *id;
    FOREACH_MAIN_ID_BEGIN (bmain, id) {
      if (conflicts.contains(id->session_uid)) {
        live_ids.add(id->session_uid, id);
      }
    }
    FOREACH_MAIN_ID_END;
    cached = nullptr;
  }
  const int lo = std::min(step_index(ustack, target),
                          step_index(ustack, BKE_undosys_tab_cursor(const_cast<UndoStack *>(ustack), tab_uid)));
  std::string refused;
  std::string gone;
  Set<uint32_t> keep, restore;
  Set<ID *> removing;
  Set<uint32_t> collections;
  auto refuse = [&](const std::string &name, const char *why) {
    refused += (refused.empty() ? "" : "; ") +
               fmt::format(fmt::runtime(RPT_("{name} ({why})")),
                           fmt::arg("name", name), fmt::arg("why", why));
  };
  for (const auto item : conflicts.items()) {
    const char *why = "";
    const Vector<IdChange> *ch = changes.lookup_ptr(item.key);
    const bool present = cached || live_ids.contains(item.key);
    const bool drops_id = present && !at_target.contains(item.key);
    const SharedFate fate = shared_fate(ustack, tab_uid, lo, ch, &why, drops_id);
    if (CLOG_CHECK(&LOG, CLG_LEVEL_DEBUG)) {
      std::string list;
      for (const IdChange &c : (ch ? *ch : Vector<IdChange>())) {
        list += " " + std::to_string(c.index) + ":" + std::to_string(c.author);
      }
      CLOG_DEBUG(&LOG,
                 "tab %u: %s %s (lo %d, live %d): changes%s",
                 tab_uid,
                 fate == SharedFate::Keep ? "keep" : fate == SharedFate::Restore ? "restore" : "refuse",
                 item.value.c_str(),
                 lo,
                 int(present),
                 list.c_str());
    }
    switch (fate) {
      case SharedFate::Keep:
        /* A missing object can stay deleted: collections drop missing entries.
         * Other missing dependencies must either be restored by their author
         * or stop the walk before a restored owner loses its link. */
        if (!present && step_owners->shared_type.lookup_default(item.key, 0) != ID_OB) {
          gone += (gone.empty() ? "" : ", ") + item.value;
        }
        keep.add(item.key);
        break;
      case SharedFate::Restore:
        restore.add(item.key);
        if (drops_id) {
          removing.add(live_ids.lookup(item.key));
        }
        if (live->shared_type.lookup_default(item.key, 0) == ID_GR) {
          collections.add(item.key);
        }
        break;
      case SharedFate::Refuse:
        refuse(item.value, why);
        break;
    }
  }
  if (!gone.empty()) {
    if (r_reason) {
      *r_reason = fmt::format(fmt::runtime(RPT_("shared with another tab at that step and gone "
                                                "since: {names} (Edit > Undo Whole Document "
                                                "walks every tab)")),
                              fmt::arg("names", gone));
    }
    return false;
  }
  if (refused.empty() && (!removing.is_empty() || !collections.is_empty())) {
    auto membership = std::make_unique<SharedMembership>();
    if (const ID *blocked = membership->check(
            *bmain, tab_uid, *live, *step_owners, keep, restore, collections, removing))
    {
      refuse(blocked->name + 2,
             RPT_("this tab made it after that step and another tab uses it now"));
    }
    else if (r_membership) {
      *r_membership = std::move(membership);
    }
  }
  if (!refused.empty()) {
    if (r_reason) {
      *r_reason = fmt::format(fmt::runtime(RPT_("shared with another tab: {names} (Edit > Undo "
                                                "Whole Document walks every tab)")),
                              fmt::arg("names", refused));
    }
    return false;
  }
  CLOG_DEBUG(&LOG,
             "tab %u: %d shared datablock(s), %d restored with the tab, the rest kept",
             tab_uid,
             int(conflicts.size()),
             int(restore.size()));
  if (r_keep) {
    *r_keep = std::move(keep);
  }
  if (r_restore) {
    *r_restore = std::move(restore);
  }
  return true;
}

bool BKE_undo_tabs_ids_owned(Main *bmain,
                             const uint32_t tab_uid,
                             const Span<ID *> ids,
                             std::string *r_reason,
                             const UndoStack *ustack,
                             const UndoStep *target)
{
  const bool single = bmain && bmain->scenes.is_single() &&
                      bmain->scenes.first()->id.session_uid == tab_uid &&
                      !BKE_undo_tab_scene_is_lane(bmain->scenes.first());
  UndoOwnerMap *live = single ? nullptr : BKE_undo_owner_map_build(bmain, nullptr);
  Vector<ID *> shared;
  if (live && !live->shared_by.is_empty()) {
    for (ID *id : ids) {
      if (id && live->shared_by.contains(id->session_uid)) {
        shared.append(id);
      }
    }
  }
  const Set<uint32_t> shared_ok = BKE_undo_tabs_shared_ok(ustack, tab_uid, target, shared);
  bool ok = true;
  for (ID *id : ids) {
    if (id == nullptr) {
      if (r_reason) {
        *r_reason = RPT_("a datablock that step edited no longer exists");
      }
      ok = false;
      break;
    }
    const uint32_t owner = (GS(id->name) == ID_SCE) ?
                               BKE_undo_tab_uid_for_scene(bmain, reinterpret_cast<Scene *>(id)) :
                               BKE_undo_owner_map_lookup(live, id->session_uid);
    /* The tab's own, or global (no tab reaches it): a Text in the editor, a
     * Brush. Another tab's, or shared, is refused. */
    if (owner == UNDO_TAB_SHARED && shared_ok.contains(id->session_uid)) {
      continue; /* shared, and no other tab touched it since this tab's cursor */
    }
    if (owner != tab_uid && owner != UNDO_TAB_DOCUMENT) {
      if (r_reason) {
        *r_reason = fmt::format(fmt::runtime(owner == UNDO_TAB_SHARED ?
                                                 RPT_("'{name}' is shared between tabs") :
                                                 RPT_("'{name}' belongs to another tab")),
                                fmt::arg("name", id->name + 2));
      }
      ok = false;
      break;
    }
  }
  BKE_undo_owner_map_free(live);
  return ok;
}

Set<uint32_t> BKE_undo_tabs_shared_ok(const UndoStack *ustack,
                                      const uint32_t tab_uid,
                                      const UndoStep *target,
                                      const Span<ID *> ids)
{
  Set<uint32_t> ok;
  if (ustack == nullptr || target == nullptr || ids.is_empty()) {
    return ok;
  }
  Map<uint32_t, ID *> watched;
  for (ID *id : ids) {
    if (id != nullptr) {
      watched.add(id->session_uid, id);
    }
  }
  const IdChanges changes = collect_id_changes(ustack, watched);
  const int lo = std::min(step_index(ustack, target),
                          step_index(ustack, BKE_undosys_tab_cursor(const_cast<UndoStack *>(ustack), tab_uid)));
  for (const auto item : watched.items()) {
    const char *why = "";
    if (shared_fate(ustack, tab_uid, lo, changes.lookup_ptr(item.key), &why) != SharedFate::Refuse) {
      ok.add(item.key);
    }
  }
  return ok;
}

}  // namespace blender
