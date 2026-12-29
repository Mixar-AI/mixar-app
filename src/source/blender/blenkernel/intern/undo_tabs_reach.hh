/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside namespace blender by undo_tabs.cc. */

static Vector<uint32_t> owner_tabs(const UndoOwnerMap *map, const uint32_t uid)
{
  const uint32_t owner = BKE_undo_owner_map_lookup(map, uid);
  if (owner == UNDO_TAB_SHARED) {
    if (const Vector<uint32_t> *tabs = map->shared_by.lookup_ptr(uid)) {
      return *tabs;
    }
    return {};
  }
  if (ELEM(owner, UNDO_TAB_DOCUMENT, UNDO_TAB_LANE)) {
    return {};
  }
  return {owner};
}

/* Scene walks also follow parents and data. Only a newly reached member
 * of the candidate's collection tree proves a link into that scene. */
static bool gained_member(Main &main, const uint32_t tab, const Set<uint32_t> &gained)
{
  for (Scene &scene : main.scenes) {
    if (scene.id.session_uid != tab || !scene.master_collection) {
      continue;
    }
    bool found = false;
    FOREACH_SCENE_COLLECTION_BEGIN (&scene, collection) {
      if (gained.contains(collection->id.session_uid)) {
        found = true;
        break;
      }
      for (const CollectionObject &member : collection->gobject) {
        if (member.ob && gained.contains(member.ob->id.session_uid)) {
          found = true;
          break;
        }
      }
      if (found) {
        break;
      }
    }
    FOREACH_SCENE_COLLECTION_END;
    return found;
  }
  return false;
}

/** The one tab whose reach changed between ``before`` and ``after`` for a datablock
 * two tabs reach (on either side); #UNDO_TAB_DOCUMENT for none, #UNDO_TAB_SHARED
 * when several tabs did. A datablock new or gone in ``after`` is an ordinary edit. */
static uint32_t reach_changed_tab(Main &main,
                                  const UndoOwnerMap *before,
                                  const UndoOwnerMap *after,
                                  const uint32_t pushing)
{
  if (before == after || (before->single_scene && before->single_scene == after->single_scene)) {
    return UNDO_TAB_DOCUMENT;
  }
  Set<uint32_t> gained;
  bool transfer = false;
  uint32_t changed = UNDO_TAB_DOCUMENT;
  for (const auto item : after->owner.items()) {
    if (item.value != UNDO_TAB_SHARED && item.value == BKE_undo_owner_map_lookup(before, item.key)) {
      continue;
    }
    const Vector<uint32_t> a = owner_tabs(before, item.key);
    if (a.is_empty()) {
      continue;
    }
    const Vector<uint32_t> b = owner_tabs(after, item.key);
    if (b.is_empty()) {
      continue;
    }
    Set<uint32_t> all;
    for (const uint32_t t : a) {
      all.add(t);
    }
    for (const uint32_t t : b) {
      all.add(t);
    }
    if (all.size() < 2) {
      continue;
    }
    for (const uint32_t t : all) {
      if (a.contains(t) != b.contains(t)) {
        if (changed != UNDO_TAB_DOCUMENT && changed != t) {
          return UNDO_TAB_SHARED;
        }
        changed = t;
        if (t == pushing || transfer) {
          continue;
        }
        if (b.contains(t)) {
          /* A root outside every scene can point into this tab's own
           * data without adding a member to the scene's collection tree. */
          if (after->orphan_claims.contains(std::pair{item.key, t})) {
            transfer = true;
            continue;
          }
          gained.add(item.key);
        }
        else {
          /* Deleting the last shared child can leave only the private
           * original using a material. Losing data alone is no unlink.
           * Linked IDs have no recorded local type, so preserve their rule. */
          const short *type = before->shared_type.lookup_ptr(item.key);
          transfer = !type || ELEM(*type, ID_OB, ID_GR);
        }
      }
    }
  }
  if (changed != UNDO_TAB_DOCUMENT && changed != pushing && !transfer &&
      (gained.is_empty() || !gained_member(main, changed, gained)))
  {
    return UNDO_TAB_DOCUMENT;
  }
  return changed;
}
