/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdio>
#include <utility>

#include "BLI_listbase_iterator.hh"
#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"
#include "DNA_collection_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BKE_collection.hh"
#include "BKE_collection_sync_batch.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_lib_remap.hh"
#include "BKE_main.hh"
#include "BKE_scene.hh"
#include "BKE_rigidbody_removal.hh"

#include "DEG_depsgraph.hh"

namespace blender::bke {

/* BKE_collection_object_find visits the optional scene master, then *all*
 * Main collections, including uninstantiated ones. Each selected object
 * is processed once. Other objects' direct links do not change. */
class CollectionMemberships {
  Map<Object *, Vector<Collection *, 1>> links_;
  bool built_ = false;

 public:
  Span<Collection *> get(Main &main, Scene *scene, Object &ob)
  {
    if (!built_) {
      auto record = [&](Collection &collection) {
        for (CollectionObject &member : collection.gobject) {
          links_.lookup_or_add_default(member.ob).append(&collection);
        }
      };
      if (scene) {
        record(*scene->master_collection);
      }
      for (Collection &collection : main.collections) {
        record(collection);
      }
      built_ = true;
    }
    const auto *links = links_.lookup_ptr(&ob);
    return links ? links->as_span() : Span<Collection *>();
  }

  void clear_groups(Main &main, Scene &scene, Object &ob)
  {
    for (Collection *collection : get(main, &scene, ob)) {
      BKE_collection_object_remove(&main, collection, &ob, false);
      DEG_id_tag_update(&collection->id, ID_RECALC_SYNC_TO_EVAL);
    }
  }
};

/* Scene-scoped operations use hierarchy order and skip non-editable
 * collections, unlike BKE_object_groups_clear. */
class EditableSceneMemberships {
  Map<Object *, Vector<Collection *, 1>> links_;
  bool indexed_ = false;
  RigidBodyRemovals rigid_;

 public:
  Span<Collection *> get(Scene &scene, Object &ob)
  {
    if (!indexed_) {
      FOREACH_SCENE_COLLECTION_BEGIN (&scene, collection) {
        if (BKE_collection_is_content_editable(collection)) {
          for (CollectionObject &member : collection->gobject) {
            links_.lookup_or_add_default(member.ob).append(collection);
          }
        }
      }
      FOREACH_SCENE_COLLECTION_END;
      indexed_ = true;
    }
    const auto *links = links_.lookup_ptr(&ob);
    return links ? links->as_span() : Span<Collection *>();
  }
  void add_from(Main &main, Scene &scene, Object &source, Object &copy)
  {
    const Span<Collection *> collections = get(scene, source);
    if (collections.is_empty()) {
      BKE_collection_object_add_notest(&main, scene.master_collection, &copy);
    }
    for (Collection *collection : collections) {
      BKE_collection_object_add_notest(&main, collection, &copy);
    }
  }

  bool unlink(Main &main, Scene &scene, Object &ob, bool free_us)
  {
    const bool rigid = ob.rigidbody_object || ob.rigidbody_constraint;
    const int old_users = ob.id.us;
    const bool old_extra = ID_EXTRA_REAL_USERS(&ob);
    if (rigid) {
      rigid_.detach(main, scene, ob);
    }
    bool removed = ob.id.us < old_users || (!old_extra && ID_EXTRA_REAL_USERS(&ob));
    auto clear_extra = [&]() {
      /* BKE_id_free_us clears local extra users after each decrement. */
      if (free_us && ob.id.us == 1 && !ID_IS_LINKED(&ob)) {
        id_us_clear_real(&ob.id);
      }
    };
    if (removed) {
      clear_extra();
    }
    /* Rigid body teardown may have just linked the master, after indexing. */
    if (rigid && BKE_collection_is_content_editable(scene.master_collection) &&
        BKE_collection_object_remove(&main, scene.master_collection, &ob, false))
    {
      removed = true;
      clear_extra();
    }
    for (Collection *collection : get(scene, ob)) {
      if (BKE_collection_object_remove(&main, collection, &ob, false)) {
        removed = true;
        clear_extra();
      }
    }
    return removed;
  }
};

/* Count linked references so removing a linked owner needs only its own outgoing links. */
class ObjectRemovalChecks {
  Main &main_;
  Map<ID *, int> indirect_;
  Set<Object *> protected_;

 public:
  explicit ObjectRemovalChecks(Main &main) : main_(main)
  {
    for (Collection &collection : main.collections) {
      if (ID_IS_OVERRIDE_LIBRARY(&collection)) {
        for (CollectionObject &member : collection.gobject) {
          protected_.add(member.ob);
        }
      }
    }
    if (main.libraries.is_empty() && !main.curlib) {
      return;
    }
    /* Match library_ID_is_used's list filter, loopback and self exclusions.
     * Embedded data inherits the top-level owner's indirect flag. */
    for (ListBaseT<ID> *list : BKE_main_lists_get(main)) {
      if (list->is_empty() || !BKE_library_id_can_use_idtype(list->first(), ID_OB)) {
        continue;
      }
      for (ID &owner : *list) {
        if (ID_IS_LINKED(&owner)) {
          BKE_library_foreach_ID_link(
              &main,
              &owner,
              [](LibraryIDLinkCallbackData *data) -> int {
                ID *target = *data->id_pointer;
                if (target && target != data->owner_id && target->id_type() == ID_OB &&
                    (data->cb_flag & IDWALK_CB_INDIRECT_USAGE) &&
                    !(data->cb_flag & IDWALK_CB_LOOPBACK))
                {
                  static_cast<ObjectRemovalChecks *>(data->user_data)
                      ->indirect_.lookup_or_add(target, 0)++;
                }
                return IDWALK_RET_NOP;
              },
              this,
              IDWALK_READONLY);
        }
      }
    }
  }

  bool indirect(Object *ob) const
  {
    return indirect_.lookup_default(&ob->id, 0) > 0;
  }

  void owner_removed(Object *ob)
  {
    if (!ID_IS_LINKED(ob)) {
      return;
    }
    BKE_library_foreach_ID_link(
        &main_,
        &ob->id,
        [](LibraryIDLinkCallbackData *data) -> int {
          ID *target = *data->id_pointer;
          if (target && target != data->owner_id && target->id_type() == ID_OB &&
              (data->cb_flag & IDWALK_CB_INDIRECT_USAGE) && !(data->cb_flag & IDWALK_CB_LOOPBACK))
          {
            static_cast<ObjectRemovalChecks *>(data->user_data)
                ->indirect_.lookup_or_add(target, 0)--;
          }
          return IDWALK_RET_NOP;
        },
        this,
        IDWALK_READONLY);
  }

  bool protected_by_override(Object *ob) const
  {
    return protected_.contains(ob);
  }
};

/* Preserve scene-only removal semantics. A global ID delete can cascade to
 * never-null users, while BKE_id_free_us does an ordinary unlink with flags 0.
 * Batch that same unlink, then free the zero-user objects in selection order. */
class SceneObjectUnlink {
  Main &main_;
  Scene &scene_;
  EditableSceneMemberships memberships_;
  Vector<Object *> pending_;
  Set<ID *> affected_;
  CollectionSyncBatch sync_batch_;

 public:
  SceneObjectUnlink(Main &main, Scene &scene) : main_(main), scene_(scene) {}

  ~SceneObjectUnlink()
  {
    flush();
  }

  void flush()
  {
    if (!pending_.is_empty()) {
      id::IDRemapper remapper;
      for (Object *ob : pending_) {
        remapper.add(&ob->id, nullptr);
      }
      sync_batch_.mark_remap();
      /* Do not replay a partially completed remap or free on scope exit. */
      Vector<Object *> objects = std::move(pending_);
      affected_.clear();
      BKE_libblock_remap_multiple(&main_, remapper, 0);
      for (Object *ob : objects) {
        /* The multiple remap has already called the notifier and editor
         * callbacks, just as in BKE_id_multi_delete. */
        BKE_id_free_ex(&main_, ob, LIB_ID_FREE_NO_UI_USER, true);
      }
    }
    sync_batch_.finish();
  }

  void before_check(Object *ob)
  {
    /* An earlier object's destruction can decrement a later one's real
     * users. Publish those decrements before testing that object. */
    if (affected_.contains(&ob->id)) {
      flush();
    }
  }

  bool remove(Object *ob, ObjectRemovalChecks &checks)
  {
    DEG_id_tag_update_ex(&main_, &ob->id, ID_RECALC_BASE_FLAGS);
    if (scene_.id.tag & ID_TAG_NO_MAIN) {
      flush();
      BKE_scene_collections_object_remove(&main_, &scene_, ob, true);
      return false;
    }
    sync_batch_.begin(main_);
    if (!memberships_.unlink(main_, scene_, *ob, true) || ob->id.us != 0) {
      return false;
    }
    checks.owner_removed(ob);
    pending_.append(ob);
    BKE_library_foreach_ID_link(
        &main_,
        &ob->id,
        [](LibraryIDLinkCallbackData *data) -> int {
          ID *target = *data->id_pointer;
          if (target && target->id_type() == ID_OB &&
              (data->cb_flag & (IDWALK_CB_USER | IDWALK_CB_USER_ONE)))
          {
            static_cast<SceneObjectUnlink *>(data->user_data)->affected_.add(target);
          }
          return IDWALK_RET_NOP;
        },
        this,
        IDWALK_READONLY);
    return true;
  }
};

/* The same checks and warning as ed::object::base_free_and_unlink. */
class JoinObjectUnlink {
  ObjectRemovalChecks checks_;
  SceneObjectUnlink batch_;
  Set<const void *> removed_;

 public:
  JoinObjectUnlink(Main &main, Scene &scene) : checks_(main), batch_(main, scene) {}

  void remove(Object *ob)
  {
    batch_.before_check(ob);
    if (ID_REAL_USERS(ob) <= 1 && ID_EXTRA_USERS(ob) == 0 && checks_.indirect(ob)) {
      printf(
          "WARNING, undeletable object '%s', should have been caught before reaching this "
          "function!",
          ob->id.name + 2);
    }
    else if (!checks_.protected_by_override(ob)) {
      if (batch_.remove(ob, checks_)) {
        removed_.add(ob);
      }
    }
  }

  bool removed(const void *ob) const
  {
    return removed_.contains(ob);
  }

  void flush()
  {
    batch_.flush();
  }
};

}  // namespace blender::bke
