/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once
#include <algorithm>
#include <unordered_map>
#include <vector>

/* Private implementation of undo_tabs_owner_map.cc. */

#include "undo_tabs_walk_ids.hh"
#include "undo_tabs_user_fold.hh"

namespace blender {

#include "undo_tabs_projection.hh"

/* Local to one owner-map build. Capture only after a trace miss, never
 * across handlers or publication. The ownership traversal uses exactly
 * the same read-only links, including references inside embedded IDs.
 * User counts have different flags and retain their own occurrence walk. */
struct UndoOwnerEdges {
  struct Range {
    size_t first, end;
  };
  std::unordered_map<ID *, Range> ranges;
  std::vector<ID *> links;

  template<class Visit> bool replay(ID *owner, Visit visit) const
  {
    const auto found = ranges.find(owner);
    if (found == ranges.end()) {
      return false;
    }
    for (size_t i = found->second.first; i < found->second.end; ++i) {
      visit(links[i]);
    }
    return true;
  }
};

/* One transient projection of the inputs of owner_map_walk and owner_map_claim_roots.
 * No ID pointers survive the call. Validate by equality, never a digest, timestamps,
 * recalc tags or a cached Main pointer. Handlers can change links without a push.
 * Main iteration order matters for orphan roots. Embedded links are visited by the
 * owning ID, loopbacks are ignored, and never-undo IDs are traversal boundaries. */
class UndoTopology {
  Vector<uint32_t> words_;
  UndoOwnerMap *owners_ = nullptr;
  /* Two endpoints, independent of stack depth. Most structural undo/redo
   * alternates between two exact traces. Keep the displaced trace only on
   * the first mismatch, never copy anything on a hit. */
  Vector<uint32_t> previous_;
  UndoOwnerMap *previous_map_ = nullptr;

 public:
  bool large_document() const
  {
    return words_.size() >= 8192 && owners_;
  }

  static bool links_present(ID *id, const Set<ID *> &present)
  {
    bool valid = true;
    return plain_links(
               id,
               [&](void *ptr) { valid &= !ptr || present.contains(static_cast<ID *>(ptr)); }) &&
           valid;
  }

  /* Prove that IDP_foreach_property would emit no ID edges. Bound the
   * walk on workers and defer arrays of groups and unrecognized types. */
  static bool no_property_links(const IDProperty *prop, int depth = 0)
  {
    if (!prop) {
      return true;
    }
    if (depth > 8) {
      return false;
    }
    if (prop->type == IDP_GROUP) {
      for (const IDProperty &child : prop->data.group) {
        if (!no_property_links(&child, depth + 1)) {
          return false;
        }
      }
      return true;
    }
    const int type = prop->type == IDP_ARRAY ? int(prop->subtype) : int(prop->type);
    return type == IDP_INT || type == IDP_FLOAT || type == IDP_DOUBLE || type == IDP_BOOLEAN ||
           (prop->type == IDP_STRING);
  }

  /* Equivalent to lib_query.cc plus mesh_foreach_id / object_foreach_id at the pin.
   * Only flatten the simple cases. Use the generic walker for overrides, animation,
   * linked properties, modifiers or when Main relations are in use. */
  template<bool users_only = false, typename Emit>
  static bool plain_links(ID *id, Emit emit, Vector<ID *> *users = nullptr)
  {
    if (id->override_library) {
      return false;
    }
    auto linked_properties = [&]() {
      return !no_property_links(id->properties) || !no_property_links(id->system_properties);
    };
    /* Both projections use these counted edges. The remaining calls to
     * emit (parent, track, texcomesh) affect reach only. Never emit a
     * partial result before deciding to use the generic walker. */
    auto user = [&](void *ptr) {
      emit(ptr);
      if (users && ptr) {
        users->append(static_cast<ID *>(ptr));
      }
    };
    if (id->id_type() == ID_ME) {
      const Mesh &me = *reinterpret_cast<Mesh *>(id);
      if (me.adt || linked_properties()) {
        return false;
      }
      if constexpr (!users_only) {
        emit(me.texcomesh);
      }
      user(me.key);
      for (int i = 0; i < me.totcol; i++) {
        user(me.mat[i]);
      }
      return true;
    }
    if (id->id_type() == ID_OB) {
      const Object &ob = *reinterpret_cast<Object *>(id);
      if (ob.adt || ob.pd || ob.pose || ob.rigidbody_constraint || ob.soft || ob.light_linking ||
          !ob.modifiers.is_empty() || !ob.greasepencil_modifiers.is_empty() ||
          !ob.constraints.is_empty() || !ob.shader_fx.is_empty() || !ob.particlesystem.is_empty() ||
          linked_properties())
      {
        return false;
      }
      user(ob.data);
      if constexpr (!users_only) {
        emit(ob.parent);
        emit(ob.track);
      }
      for (int i = 0; i < ob.totcol; i++) {
        user(ob.mat[i]);
      }
      user(ob.instance_collection);
      return true;
    }
    return false;
  }

  void clear()
  {
    BKE_undo_owner_map_free(owners_);
    owners_ = nullptr;
    words_.clear_and_shrink();
    BKE_undo_owner_map_free(previous_map_);
    previous_map_ = nullptr;
    previous_.clear_and_shrink();
  }

  /* The cache owns one reference even if the referring step is pruned. */
  void remember(UndoOwnerMap *map)
  {
    owners_ = undo_tabs_owner_retain(map);
  }

  UndoOwnerMap *match(Main *bmain,
                      Set<uint32_t> *in_edit = nullptr,
                      UndoWalkIDs *walk = nullptr,
                      UndoUserFold *users = nullptr,
                      const std::vector<UndoPlainTrace> *projected = nullptr,
                      UndoOwnerEdges *edges = nullptr)
  {
    /* Only this transient cache owns the trace. Compare in place, replacing
     * differing words as we go. A hit does no trace allocation or writes. */
    size_t offset = 0;
    bool same = true;
    Vector<uint32_t> displaced;
    auto miss = [&]() {
      if (same && owners_ && owners_->single_scene) {
        displaced = words_;
      }
      same = false;
    };
    auto put = [&](const uint32_t value) {
      if (offset == size_t(words_.size())) {
        miss();
        words_.append(value);
      }
      else if (words_[offset] != value) {
        miss();
        words_[offset] = value;
      }
      ++offset;
    };
    bool valid = true;
    bool same_names = true;
    if (walk && words_.size() >= 8192) {
      walk->offsets.resize(words_.size() / 2, UINT32_MAX);
    }
    auto check_name = [&](uint32_t uid, const ID *id) {
      if (owners_ && owners_->shared) {
        if (const auto *name = owners_->shared_name.lookup_ptr(uid)) {
          same_names &= *name == id->name + 2;
        }
      }
    };
    auto visit = [&](ID *id) {
      /* The same reverse-list, forward-ID order as MainAllIDsIterator.
       * gather_local_ids_to_write(undo) includes UI, globals and unused IDs. */
      const bool local = id->id_type() != ID_LI && !ID_IS_LINKED(id);
      if (walk && local) {
        walk->writer_ids.append(id);
      }
      else if (walk && ID_IS_LINKED(id)) {
        walk->linked_ids.append(id);
      }
      if (users) {
        users->begin(id);
      }
      const IDTypeInfo *info = BKE_idtype_get_info_from_id(id);
      if (info && (info->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO)) {
        if (users) {
          users->other.append(id);
        }
        if (walk && !ID_IS_LINKED(id)) {
          walk->never_undo.append(id);
        }
        return;
      }
      if (in_edit && id->id_type() == ID_OB) {
        const Object *ob = reinterpret_cast<const Object *>(id);
        if (ob->data && BKE_object_is_in_editmode(ob)) {
          in_edit->add(ob->data->session_uid);
        }
      }
      const uint32_t uid = id->session_uid;
      if (walk && local) {
        if (uid < walk->offsets.size()) {
          walk->offsets[uid] = uint32_t(walk->entries.size());
        }
        walk->entries.push_back({uid, id});
      }
      if (walk && id->id_type() == ID_OB && reinterpret_cast<Object *>(id)->mode != OB_MODE_OBJECT) {
        walk->sessions.append(id);
      }
      if (!uid || (id->flag & ID_FLAG_EMBEDDED_DATA)) {
        valid = false;
      }
      put(uid);
      put(uint32_t(id->id_type()));
      put(ID_IS_LINKED(id) ? 1u : 0u);
      if (id->id_type() == ID_SCE) {
        put(BKE_undo_tab_scene_is_lane(reinterpret_cast<Scene *>(id)) ? 1u : 0u);
      }
      check_name(uid, id);
      auto emit = [&](const void *pointer) {
        const ID *ref = static_cast<const ID *>(pointer);
        if (ref == nullptr || (ref->flag & ID_FLAG_EMBEDDED_DATA)) {
          return;
        }
        if (!ref->session_uid || (ref->tag & ID_TAG_NO_MAIN)) {
          /* Tool settings may refer to a brush outside Main. Such references
           * contribute neither a record nor outgoing edges to owner_map_walk. */
          const IDTypeInfo *ref_info = BKE_idtype_get_info_from_id(ref);
          if (ref_info && (ref_info->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO)) {
            return;
          }
          valid = false;
        }
        put(ref->session_uid);
      };
      const bool count = users && !(id->tag & ID_TAG_NO_USER_REFCOUNT) && !ID_IS_LINKED(id);
      const bool plain = !bmain->relations && !ID_IS_LINKED(id) && !id->asset_data &&
                         plain_links(id, emit, count ? &users->counted : nullptr);
      /* These three callbacks have no INCLUDE_UI branch. Share the
       * generic traversal, including user flags on loopback links. */
      const bool fold = count && !plain && !bmain->relations &&
                        (id->id_type() == ID_OB || id->id_type() == ID_ME ||
                         id->id_type() == ID_GR);
      if (users && (!count || (!plain && !fold))) {
        /* UI and generic users need INCLUDE_UI, which must never
         * contribute to tab ownership. Defer them to the exact fold. */
        users->other.append(id);
      }
      if (!plain) {
        const bool record = edges && (!same || !owners_);
        const size_t first = record ? edges->links.size() : 0;
        BKE_library_foreach_ID_link(
            bmain,
            id,
            [&](LibraryIDLinkCallbackData *data) -> int {
              if (fold && *data->id_pointer) {
                if (data->cb_flag & IDWALK_CB_USER) {
                  users->counted.append(*data->id_pointer);
                }
                if (data->cb_flag & IDWALK_CB_USER_ONE) {
                  users->ensured.append(*data->id_pointer);
                }
              }
              if (!(data->cb_flag & IDWALK_CB_LOOPBACK)) {
                emit(*data->id_pointer);
                if (record && *data->id_pointer) {
                  edges->links.push_back(*data->id_pointer);
                }
              }
              return IDWALK_RET_NOP;
            },
            nullptr,
            IDWALK_READONLY);
        if (record) {
          edges->ranges.emplace(id, UndoOwnerEdges::Range{first, edges->links.size()});
        }
      }
      put(0u);
    };
    if (projected) {
      if (walk) {
        walk->writer_ids.reserve(projected->size());
        walk->entries.reserve(projected->size());
      }
      for (const auto &row : *projected) {
        if (row.count < 0) {
          visit(row.id);
          continue;
        }
        /* A name change on a shared plain owner invalidates the author
         * projection just as it does on the generic traversal. */
        check_name(row.uid, row.id);
        if (row.edit && in_edit) {
          in_edit->add(row.edit);
        }
        if (walk) {
          walk->writer_ids.append(row.id);
          if (row.uid < walk->offsets.size()) {
            walk->offsets[row.uid] = uint32_t(walk->entries.size());
          }
          walk->entries.push_back({row.uid, row.id});
          if (row.mode) {
            walk->sessions.append(row.id);
          }
        }
        put(row.uid);
        put(row.type);
        put(0u);
        for (int i = 0; i < row.count; ++i) {
          put(row.targets[i]);
        }
        put(0u);
      }
    }
    else {
      ID *id;
      FOREACH_MAIN_ID_BEGIN (bmain, id) {
        visit(id);
      }
      FOREACH_MAIN_ID_END;
    }
    if (users) {
      users->finish(bmain);
    }

    if (valid && owners_ && same_names && same && offset == size_t(words_.size())) {
      return undo_tabs_owner_retain(owners_);
    }
    if (!valid) {
      clear();
      return nullptr;
    }
    miss();
    words_.resize(offset);
    UndoOwnerMap *hit = nullptr;
    if (previous_map_ && previous_.size() == words_.size() &&
        std::equal(words_.begin(), words_.end(), previous_.begin()))
    {
      hit = undo_tabs_owner_retain(previous_map_);
    }
    BKE_undo_owner_map_free(previous_map_);
    previous_map_ = displaced.is_empty() ? nullptr : undo_tabs_owner_retain(owners_);
    previous_ = std::move(displaced);
    BKE_undo_owner_map_free(owners_);
    owners_ = hit;
    return hit ? undo_tabs_owner_retain(hit) : nullptr;
  }

  /* Build both traces in disposable caches so the oracle cannot alter
   * either endpoint of the actual undo history. */
  static bool verify_projection(Main *main, const std::vector<UndoPlainTrace> &rows)
  {
    UndoTopology candidate, reference;
    UndoWalkIDs projected, original;
    Set<uint32_t> a, b;
    candidate.match(main, &a, &projected, nullptr, &rows);
    reference.match(main, &b, &original);
    return candidate.words_ == reference.words_ && a == b && projected.sessions == original.sessions &&
           projected.writer_ids == original.writer_ids && projected.linked_ids == original.linked_ids &&
           projected.never_undo == original.never_undo;
  }

  bool cacheable() const
  {
    return !words_.is_empty();
  }
};

}  // namespace blender
