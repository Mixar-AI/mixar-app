/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private implementation of undo_tabs_partial.cc. */

namespace blender {

/* Use the same partition during preflight and decode. In particular a shared
 * owner that this tab did not edit keeps all of its outgoing pointers. */
static inline bool tab_restores(const uint32_t uid,
                                const uint32_t tab,
                                const UndoOwnerMap &live,
                                const UndoOwnerMap &target,
                                const Set<uint32_t> &keep,
                                const Set<uint32_t> &restore)
{
  if (restore.contains(uid)) {
    return true;
  }
  if (keep.contains(uid)) {
    return false;
  }
  return BKE_undo_owner_map_lookup(&target, uid) == tab ||
         (&live != &target && BKE_undo_owner_map_lookup(&live, uid) == tab);
}

/* Sharing by reach does not imply a second collection link. A single member
 * of a shared collection produces a Base in each participating view layer.
 * Only those derived links can be discarded from an otherwise kept scene. */
struct SharedMembership {
  Set<uint32_t> scenes;
  Set<uint32_t> collections;
  /* Only direct members can have disposable bases in retained scenes. */
  Set<Object *> objects;
  Set<const void *> derived;

  const ID *check(Main &main,
                  const uint32_t tab,
                  const UndoOwnerMap &live,
                  const UndoOwnerMap &target,
                  const Set<uint32_t> &keep,
                  const Set<uint32_t> &restore,
                  const Set<uint32_t> &changed,
                  const Set<ID *> &removing)
  {
    /* A shared owner can also be an orphan root or an instance target. Require
     * real collection membership in the pressing and a retained scene. */
    Set<Collection *> local, foreign;
    for (Scene &scene : main.scenes) {
      if (!scene.master_collection) {
        continue;
      }
      const bool own = scene.id.session_uid == tab;
      FOREACH_SCENE_COLLECTION_BEGIN (&scene, collection) {
        if (changed.contains(collection->id.session_uid)) {
          if (own) {
            local.add(collection);
          }
          else {
            foreign.add(collection);
            scenes.add(scene.id.session_uid);
          }
        }
      }
      FOREACH_SCENE_COLLECTION_END;
    }
    Set<ID *> eligible;
    for (Collection *collection : foreign) {
      collections.add(collection->id.session_uid);
      if (!local.contains(collection) || removing.is_empty()) {
        continue;
      }
      for (CollectionObject &member : collection->gobject) {
        Object *ob = member.ob;
        if (!ob || !removing.contains(&ob->id) || !objects.add(ob)) {
          continue;
        }
        eligible.add(&ob->id);
        if (ob->data && removing.contains(ob->data)) {
          eligible.add(ob->data);
          if (Key *key = BKE_key_from_id(ob->data); key && removing.contains(&key->id)) {
            eligible.add(&key->id);
          }
        }
      }
    }
    /* Every ID in removing already passed the author check. A shared child
     * can be the only path from another scene to a private parent, and the
     * parent in turn to its data. Follow forward links only within the same
     * removal, never through an ID that survives. Visit each owner at most
     * once, even for cycles and many children with the same parent. */
    if (eligible.size() != removing.size()) {
      Vector<ID *> pending;
      for (ID *id : eligible) {
        pending.append(id);
      }
      while (!pending.is_empty() && eligible.size() != removing.size()) {
        ID *owner = pending.pop_last();
        BKE_library_foreach_ID_link(
            nullptr,
            owner,
            [&](LibraryIDLinkCallbackData *link) -> int {
              ID *id = *link->id_pointer;
              if (!(link->cb_flag & IDWALK_CB_LOOPBACK) && id && removing.contains(id) &&
                  eligible.add(id))
              {
                pending.append(id);
              }
              return IDWALK_RET_NOP;
            },
            nullptr,
            IDWALK_READONLY);
      }
      for (ID *id : removing) {
        if (!eligible.contains(id)) {
          return id;
        }
      }
    }
    if (removing.is_empty()) {
      return nullptr;
    }

    /* Match the exact pointer slots. A camera, an embedded
     * master collection member or a custom property can name the same object
     * as a disposable base. New bases may inherit selection from the object.
     * The active base is an explicit choice in that layer. */
    for (Scene &scene : main.scenes) {
      if (!scenes.contains(scene.id.session_uid)) {
        continue;
      }
      for (ViewLayer &layer : scene.view_layers) {
        for (Base &base : layer.object_bases) {
          if (base.object && objects.contains(base.object)) {
            if (layer.basact == &base || layer.runtime->inspection_frozen ||
                scene.master_collection->runtime->inspection_frozen)
            {
              return &base.object->id;
            }
            derived.add(&base.object);
          }
        }
      }
    }

    /* Include non-counting links such as parenting and embedded data.
     * Use the actual slots even if Main has cached relations. Editor-only
     * references go through the reader's ordinary no-undo UI remap. */
    ID *owner;
    FOREACH_MAIN_ID_BEGIN (&main, owner) {
      if (tab_restores(owner->session_uid, tab, live, target, keep, restore)) {
        continue;
      }
      ID *blocked = nullptr;
      BKE_library_foreach_ID_link(
          nullptr,
          owner,
          [&](LibraryIDLinkCallbackData *link) -> int {
            if (*link->id_pointer && removing.contains(*link->id_pointer) &&
                !derived.contains(link->id_pointer))
            {
              blocked = *link->id_pointer;
              return IDWALK_RET_STOP_ITER;
            }
            return IDWALK_RET_NOP;
          },
          nullptr,
          IDWALK_READONLY);
      if (blocked) {
        return blocked;
      }
    }
    FOREACH_MAIN_ID_END;
    return nullptr;
  }
};

}  // namespace blender
