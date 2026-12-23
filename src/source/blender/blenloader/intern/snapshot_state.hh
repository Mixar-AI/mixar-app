/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Main thread only. Blender's normal validation can delete orphan keys,
 * repair names and reset user counts. Refuse malformed recovery inputs
 * instead. Local name uniqueness is checked during gather. */
static bool snapshot_valid(Main &main)
{
  if (main.libraries.first() && !BKE_main_namemap_validate(main)) {
    return false;
  }
  if (main.shapekeys.first()) {
    for (Key &key : main.shapekeys) {
      if (!key.from) {
        return false;
      }
    }
    for (ID &id : MainAllIDsIterator(main)) {
      if (!ID_IS_LINKED(&id) && BKE_key_idtype_support(id.id_type())) {
        Key *key = BKE_key_from_id(&id);
        if (key && key->from != &id) {
          return false;
        }
      }
    }
  }
  return true;
}

struct SnapshotState {
  struct Link {
    ID *id;
    int tag;
    short flag;
  };
  std::vector<Link> links;
  std::vector<std::pair<Library *, Library *>> parents;
  Map<ID *, IDOverrideLibrary *> overrides;

  void remember(ID &id)
  {
    links.push_back({&id, id.tag, id.flag});
  }

  /* Mirror propagate_status_to_embedded_ids and id_lib_extern in lib_id.cc. */
  void preserve_links(Main &main)
  {
    for (Library &lib : main.libraries) {
      parents.emplace_back(&lib, lib.runtime->parent);
    }
    for (ID &id : MainAllIDsIterator(main)) {
      if (!ID_IS_LINKED(&id)) {
        continue;
      }
      remember(id);
      if (bNodeTree *tree = bke::node_tree_from_id(&id)) {
        remember(tree->id);
      }
      if (id.id_type() == ID_SCE) {
        if (Collection *master = id_cast<Scene &>(id).master_collection) {
          remember(master->id);
        }
      }
    }
  }

  /* Compare against the real owner, but create operations only on a
   * private copy. RNA_OVERRIDE_COMPARE_RESTORE can edit live properties. */
  void prepare_override(Main &main, ID &id)
  {
    ID *reference = id.override_library->reference;
    if (ID_MISSING(reference)) {
      return;
    }
    ID copy{};
    const int users = reference->us;
    const int tag = reference->tag;
    BKE_lib_override_library_copy(&copy, &id, true);
    /* Undo the temporary id_us_plus, including the extra-user case. */
    reference->us = users;
    reference->tag = tag;
    overrides.add_new(&id, copy.override_library);
    PointerRNA local = RNA_id_pointer_create(&id);
    PointerRNA linked = RNA_id_pointer_create(reference);
    eRNAOverrideMatchResult result = RNA_OVERRIDE_MATCH_RESULT_INIT;
    RNA_struct_override_matches(&main, &local, &linked, nullptr, 0, copy.override_library,
                                RNA_OVERRIDE_COMPARE_CREATE, &result);
  }

  ~SnapshotState()
  {
    for (IDOverrideLibrary *copy : overrides.values()) {
      BKE_lib_override_library_free(&copy, false);
    }
    for (const Link &old : links) {
      constexpr int tags = ID_TAG_EXTERN | ID_TAG_INDIRECT;
      old.id->tag = (old.id->tag & ~tags) | (old.tag & tags);
      SET_FLAG_FROM_TEST(old.id->flag, old.flag & ID_FLAG_INDIRECT_WEAK_LINK,
                         ID_FLAG_INDIRECT_WEAK_LINK);
    }
    for (auto [lib, parent] : parents) {
      lib->runtime->parent = parent;
    }
  }
};
