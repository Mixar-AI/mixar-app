/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdio>
#include <cstdlib>
#include <map>
#include <set>
#include <string>

#include "BKE_collection.hh"
#include "BKE_layer.hh"
#include "BKE_library.hh"
#include "DNA_layer_types.h"

namespace blender {

/* Independent of address tokens, header sharing and reader reuse. Capture
 * direct links before encoding, then check both links and public iteration.
 * Never populate the collection object cache to obtain the expected result. */
struct UndoLinkCheck {
  using Members = std::set<uint32_t>;
  using Key = std::pair<uint32_t, std::string>;
  std::map<Key, Members> links;
  std::map<uint32_t, std::string> names;

  std::map<std::pair<std::string, std::string>, uint32_t> linked;

  static bool enabled()
  {
    const char *flag = std::getenv("MIXAR_UNDO_VERIFY");
    return flag && STREQ(flag, "1");
  }

  [[noreturn]] void fail(const Key &key, uint32_t member, const char *why) const
  {
    const auto name = [&](uint32_t uid) {
      const auto it = names.find(uid);
      return it == names.end() ? "?" : it->second.c_str();
    };
    std::fprintf(stderr,
                 "UNDO_LINKS result=%s owner=%s uid=%u link=%s member=%s uid=%u\n",
                 why, name(key.first), key.first, key.second.c_str(), name(member), member);
    std::fflush(stderr);
    std::abort();
  }

  explicit UndoLinkCheck(Main &main, const UndoLinkCheck *saved = nullptr)
  {
    std::map<const void *, uint32_t> ids;
    auto add = [&](const ID &id) {
      uint32_t uid = id.session_uid;
      /* A library reload can replace a placeholder's session UID. Match
       * the reader's fallback within the same library, including ID type. */
      if (id.lib) {
        const auto key = std::make_pair(std::string(id.lib->runtime->filepath_abs),
                                        std::string(id.name));
        if (saved) {
          const auto it = saved->linked.find(key);
          if (it != saved->linked.end()) {
            uid = it->second;
          }
        }
        else {
          linked.emplace(key, uid);
        }
      }
      names[uid] = id.name;
      ids[&id] = uid;
    };
    for (const Object &ob : main.objects) {
      add(ob.id);
    }
    for (const Collection &collection : main.collections) {
      add(collection.id);
    }
    for (const Scene &scene : main.scenes) {
      add(scene.id);
    }
    auto record = [&](Key key, const auto &items, auto pointer) {
      Members &members = links[key];
      for (const auto &item : items) {
        const auto it = ids.find(pointer(item));
        if (it == ids.end() || !members.insert(it->second).second) {
          members.insert(0);
        }
      }
    };
    auto collection_links = [&](uint32_t uid, const Collection &collection) {
      record({uid, "objects"}, collection.gobject, [](auto &link) { return link.ob; });
      record({uid, "children"}, collection.children, [](auto &link) { return link.collection; });
    };
    for (const Collection &collection : main.collections) {
      collection_links(ids.at(&collection.id), collection);
    }
    for (const Object &ob : main.objects) {
      Members &parent = links[{ids.at(&ob.id), "parent"}];
      if (ob.parent) {
        parent.insert(ids[ob.parent]);
      }
    }
    for (Scene &scene : main.scenes) {
      const uint32_t uid = ids.at(&scene.id);
      if (!scene.master_collection) {
        continue;
      }
      collection_links(uid, *scene.master_collection);
      Members &objects = links[{uid, "scene"}];
      if (saved) {
        FOREACH_SCENE_OBJECT_BEGIN (&scene, ob) {
          if (!objects.insert(ids[ob]).second) {
            objects.insert(0);
          }
        }
        FOREACH_SCENE_OBJECT_END;
      }
      else {
        Members seen;
        auto visit = [&](auto &self, uint32_t owner) -> void {
          if (!seen.insert(owner).second) {
            return;
          }
          const Members &direct = links.at({owner, "objects"});
          objects.insert(direct.begin(), direct.end());
          for (uint32_t child : links.at({owner, "children"})) {
            if (child) {
              self(self, child);
            }
          }
        };
        visit(visit, uid);
      }
      for (ViewLayer &layer : scene.view_layers) {
        if (saved) {
          BKE_view_layer_synced_ensure(main, &scene, &layer);
        }
        if (BKE_view_layer_is_synced(layer)) {
          record({uid, "bases/" + std::string(layer.name)},
                 *BKE_view_layer_object_bases_get(&layer),
                 [](auto &base) { return base.object; });
        }
      }
    }
  }

  void check(Main &main) const
  {
    const UndoLinkCheck live(main, this);
    for (const auto &[key, saved] : links) {
      if (BKE_undo_tabs_partial_decide(key.first, true) != UndoPartialDecision::Restore) {
        continue;
      }
      const auto it = live.links.find(key);
      if (it == live.links.end()) {
        fail(key, key.first, "missing_owner");
      }
      for (uint32_t uid : saved) {
        if (!uid || !it->second.contains(uid)) {
          fail(key, uid, "missing");
        }
      }
      for (uint32_t uid : it->second) {
        if (!uid || !saved.contains(uid)) {
          live.fail(key, uid, "unexpected");
        }
      }
    }
    for (const auto &[key, members] : live.links) {
      if (members.contains(0) &&
          BKE_undo_tabs_partial_decide(key.first, true) == UndoPartialDecision::Restore)
      {
        fail(key, 0, "unresolved");
      }
    }
    std::fprintf(stderr, "UNDO_LINKS result=ok owners=%zu\n", names.size());
  }
};

}  // namespace blender
