/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <unordered_map>

#include "undo_tabs_property_blocks.hh"
#include "undo_tabs_values.hh"

namespace blender::undo_tabs {

struct PropertyPatch {
  ID *id;
  IDProperty *custom = nullptr, *system = nullptr;

  IDProperty **dst_custom, **dst_system;
  explicit PropertyPatch(ID *owner, ViewLayer *layer = nullptr)
      : id(owner),
        dst_custom(layer ? &layer->id_properties : &owner->properties),
        dst_system(layer ? &layer->system_properties : &owner->system_properties)
  {
  }
  PropertyPatch(const PropertyPatch &) = delete;
  PropertyPatch &operator=(const PropertyPatch &) = delete;
  ~PropertyPatch()
  {
    /* The graph proof requires exactly the same counted links. Neither
     * abandoning the candidate nor retiring the old tree changes users. */
    if (custom) {
      IDP_FreeProperty_ex(custom, false);
    }
    if (system) {
      IDP_FreeProperty_ex(system, false);
    }
  }

#include "undo_tabs_property_values.hh"

  void publish(bool release)
  {
    if (!numbers.empty()) {
      for (const auto &item : numbers) {
        memcpy(item.dst, item.bytes.data(), item.bytes.size());
      }
      return;
    }
    /* Invalidate all RNA views owned by the original ID before any
     * substructure can disappear. IDP_FreeProperty_ex also runs Mixar's
     * address-keyed release hook for group, array and UI wrappers. */
    if (release) {
      BKE_libblock_free_data_py(id);
      id->py_instance = nullptr;
    }
    std::swap(*dst_custom, custom);
    std::swap(*dst_system, system);
  }
};

struct PropertyPlan {
  std::vector<std::unique_ptr<PropertyPatch>> patches;
  Map<uint64_t, uint32_t> links;
  std::string detail;
  std::string root_name;
  std::unordered_map<std::string, std::string> schema;
  std::unordered_map<uint64_t, std::string> link_paths;

  const char *fail(const ID &id, const std::string &what)
  {
    detail = what + " id=" + id.name;
    return detail.c_str();
  }

  /* Compare paths as individual components. Names containing dots or
   * brackets cannot alias a nested property. Resolve ID keys only against
   * the corresponding live property, then certify address and session UID
   * against the target file. Never dereference saved ID tokens. */
  bool check(IDProperty *live, IDProperty *target, const std::string &path, int depth = 0)
  {
    if (!live && !target) {
      return true;
    }
    if (depth > 128) {
      detail = path + " depth";
      return false;
    }
    if (live && target && (live->type != target->type || live->subtype != target->subtype)) {
      return check(live, nullptr, path, depth) && check(nullptr, target, path, depth);
    }
    const IDProperty *p = live ? live : target;
    if (depth == 1) {
      root_name = p->name;
    }
    /* A collection entry can also be addressed by its name. A string
     * resize alone (chat and progress text) does not change its layout. */
    if (depth && (!live || !target || live->flag != target->flag ||
                  (p->type != IDP_STRING && p->type != IDP_GROUP && live->len != target->len) ||
                  (p->type == IDP_STRING && !strcmp(p->name, "name") &&
                   (live->len != target->len ||
                    (live->len && memcmp(live->data.pointer, target->data.pointer, live->len))))))
    {
      schema.try_emplace(root_name, path);
    }
    if (p->type == IDP_ID) {
      void *before = live ? live->data.pointer : nullptr;
      void *after = target ? target->data.pointer : nullptr;
      if (before != after || (before && live->flag != target->flag)) {
        detail = path + " ID link";
        return false;
      }
      if (before) {
        target->data.pointer = before;
        links.add(uint64_t(before), 0);
        link_paths.try_emplace(uint64_t(before), path);
      }
    }
    else if (p->type == IDP_GROUP) {
      auto child = [](IDProperty *root) -> IDProperty * {
        return root ? root->data.group.first() : nullptr;
      };
      auto *a = child(live), *b = child(target);
      while (a || b) {
        const std::string name = a ? a->name : b->name;
        const std::string here = path.empty() ? name : path + "." + name;
        if (a && b && strcmp(a->name, b->name)) {
          /* Insertion or reorder. Look up by name, also checking removals. */
          for (auto *item = child(live); item; item = item->next) {
            auto *other = IDP_GetPropertyFromGroup(target, item->name);
            if (!check(item, other, (path.empty() ? "" : path + ".") + item->name, depth + 1)) {
              return false;
            }
          }
          for (auto *item = child(target); item; item = item->next) {
            if (!IDP_GetPropertyFromGroup(live, item->name) &&
                !check(nullptr, item, (path.empty() ? "" : path + ".") + item->name, depth + 1))
            {
              return false;
            }
          }
          return true;
        }
        if (!check(a, b, here, depth + 1)) {
          return false;
        }
        a = a ? a->next : nullptr;
        b = b ? b->next : nullptr;
      }
    }
    else if (p->type == IDP_IDPARRAY || (p->type == IDP_ARRAY && p->subtype == IDP_GROUP)) {
      auto item = [](IDProperty *root, int i) -> IDProperty * {
        if (!root || i >= root->len) {
          return nullptr;
        }
        void *data = root->data.pointer;
        return root->type == IDP_IDPARRAY ? static_cast<IDProperty *>(data) + i :
                                            static_cast<IDProperty **>(data)[i];
      };
      for (int i = 0; i < std::max(live ? live->len : 0, target ? target->len : 0); i++) {
        if (!check(
                item(live, i), item(target, i), path + "[" + std::to_string(i) + "]", depth + 1))
        {
          return false;
        }
      }
    }
    return true;
  }

  const char *read(ID &id, const PropertySlice &target, PropertyPatch &patch)
  {
    if (!target.decode(patch.custom, patch.system)) {
      return fail(id, "property DATA");
    }
    if (!check(*patch.dst_custom, patch.custom, "") || !check(*patch.dst_system, patch.system, ""))
    {
      return fail(id, detail);
    }
    return nullptr;
  }

  const char *stage(ID &id,
                    const PropertySlice &before,
                    const PropertySlice &target,
                    ViewLayer *layer = nullptr)
  {
    auto patch = std::make_unique<PropertyPatch>(&id, layer);
    if (!patch->numeric_only(before, target)) {
      if (const char *why = read(id, target, *patch)) {
        return why;
      }
    }
    patches.push_back(std::move(patch));
    return nullptr;
  }

  const char *validate(Main &main, const MemFile &file)
  {
    if (patches.empty() && links.is_empty() && schema.empty()) {
      return nullptr;
    }
    if (main.relations) {
      return "cached Main pointer links";
    }
    if (!links.is_empty()) {
      if (file.pages) {
        return "paged property links";
      }
      ID *id;
      FOREACH_MAIN_ID_BEGIN (&main, id) {
        if (uint32_t *uid = links.lookup_ptr(uint64_t(id))) {
          *uid = id->session_uid;
        }
      }
      FOREACH_MAIN_ID_END;
      uint32_t prev = 0;
      for (const MemFileChunk &chunk : file.chunks) {
        const uint32_t uid = chunk.id_session_uid;
        if (uid && uid != prev && chunk.size >= 16) {
          uint64_t key;
          memcpy(&key, chunk.buf + 8, sizeof(key));
          if (links.lookup_default(key, 0) == uid) {
            links.remove(key);
          }
        }
        prev = uid;
      }
      if (!links.is_empty()) {
        for (const auto &[key, path] : link_paths) {
          if (links.contains(key)) {
            detail = "property ID address: " + path;
            break;
          }
        }
        return detail.c_str();
      }
    }
    /* Driver targets and FCurves use RNA path resolution at graph build.
     * A newly resolvable path can require a new ID_PROPERTY operation.
     * Keep ordinary scalar edits even on animated IDs. */
    if (!schema.empty()) {
      auto inspect = [&](const char *path) {
        if (!path || !detail.empty()) {
          return;
        }
        for (const auto &[key, changed] : schema) {
          /* Conservative across owners and escaped/malformed RNA paths.
           * Include context-property targets without an explicit ID. */
          if (key.empty() || strchr(path, '\\') || strstr(path, key.c_str())) {
            detail = "animated property layout: " + changed + " (" + path + ")";
            break;
          }
        }
      };
      BKE_fcurves_main_cb(&main, [&](ID *, FCurve *curve) {
        inspect(curve->rna_path_ptr);
        if (curve->driver) {
          for (const DriverVar &var : curve->driver->variables) {
            for (int i = 0; i < var.num_targets; ++i) {
              inspect(var.targets[i].rna_path);
            }
          }
        }
      });
      if (!detail.empty()) {
        return detail.c_str();
      }
    }
    return nullptr;
  }
};

}  // namespace blender::undo_tabs
