/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Capture values before the normal copy frees the old allocations. Walk inline DNA
 * fields, never padding, runtime caches or raw addresses of duplicated storage.
 * Compare remapped references explicitly and normalize owned list links to order. */
struct SceneSnapshot {
  struct Field {
    StringRef type, name;
    size_t offset;
  };
  std::vector<Field> fields;
  std::vector<unsigned char> values;
  const char *side;
  bool valid = true;

  void invalid(StringRef type, StringRef member, const char *rule, int actual, int expected)
  {
    if (valid) {
      fprintf(stderr,
              "MIXAR_DEG_EVAL stage=scene result=invalid side=%s struct=%.*s member=%.*s "
              "rule=%s actual=%d expected=%d\n",
              side,
              int(type.size()),
              type.data(),
              int(member.size()),
              member.data(),
              rule,
              actual,
              expected);
    }
    valid = false;
  }

  void record(StringRef name, const void *ptr, size_t size, StringRef type = "Scene")
  {
    fields.push_back({type, name, values.size()});
    auto *bytes = static_cast<const unsigned char *>(ptr);
    values.insert(values.end(), bytes, bytes + size);
  }

  template<typename T> void value(StringRef name, T v, StringRef type = "Scene")
  {
    record(name, &v, sizeof(v), type);
  }

  void scalars(StringRef type, const unsigned char *data, int size)
  {
    const SDNA *dna = DNA_sdna_current_get();
    /* Use the C++ names throughout. In particular the static DNA name for
     * CollectionObject is GroupObject, including in current in-memory SDNA. */
    const int index = DNA_struct_find_with_alias(dna, type);
    if (index < 0) {
      invalid(type, "-", "alias_lookup", index, 0);
      return;
    }
    if (DNA_struct_size(dna, index) != size) {
      invalid(type, "-", "struct_size", DNA_struct_size(dna, index), size);
      return;
    }
    const SDNA_Struct *def = dna->structs[index];
    int offset = 0;
    for (int i = 0; i < def->members_num; ++i) {
      const SDNA_StructMember &member = def->members[i];
      const StringRef name = dna->alias.members[member.member_index];
      const StringRef field_type = dna->alias.types[member.type_index];
      const int bytes = DNA_struct_member_size(dna, member.type_index, member.member_index);
      if (bytes < 0 || bytes > size - offset) {
        invalid(type, name, "member_bounds", bytes, size - offset);
        return;
      }
      if (!name.startswith("*") && !name.startswith("(*") && !name.startswith("_pad") &&
          field_type != "ID")
      {
        if (DNA_struct_find_with_alias(dna, field_type) < 0) {
          record(name, data + offset, bytes, type);
        }
        else {
          const int stride = dna->types_size[member.type_index];
          if (stride <= 0 || bytes % stride != 0) {
            invalid(type, name, "nested_stride", bytes, stride);
            return;
          }
          for (int j = 0; j < bytes; j += stride) {
            scalars(field_type, data + offset + j, stride);
          }
        }
      }
      offset += bytes;
    }
    if (offset != size) {
      invalid(type, "<end>", "member_extent", offset, size);
    }
  }

  template<typename T> void capture(StringRef type, const T &data)
  {
    scalars(type, reinterpret_cast<const unsigned char *>(&data), sizeof(T));
  }

  void collections(const ViewLayer &layer,
                   const ListBaseT<LayerCollection> &items,
                   const Collection *master)
  {
    for (const LayerCollection &lc : items) {
      capture("LayerCollection", lc);
      /* The scene copy duplicates the embedded master, ordinary collections are remapped. */
      value("master", master && lc.collection == master, "LayerCollection");
      if (!master || lc.collection != master) {
        value("collection", lc.collection, "LayerCollection");
      }
      value("active_collection", layer.active_collection == &lc, "ViewLayer");
      collections(layer, lc.layer_collections, nullptr);
    }
    value("end_collections", true, "LayerCollection");
  }

#include "sparse_scene_owned.inc"

  SceneSnapshot(const Scene &scene, const char *side) : side(side)
  {
    capture("Scene", scene);
    owned_data(scene);
    record("id.name", scene.id.name, sizeof(scene.id.name));
    value("id.orig_id", scene.id.orig_id);
    value("id.recalc", scene.id.recalc);
    value("camera", scene.camera);
    value("world", scene.world);
    value("set", scene.set);
    value("toolsettings", scene.toolsettings);
    value("clip", scene.clip);
    value("master_collection", scene.master_collection != nullptr);
    if (scene.master_collection) {
      properties("master_properties", scene.master_collection->id.properties);
      properties("master_system_properties", scene.master_collection->id.system_properties);
      for (const CollectionObject &item : scene.master_collection->gobject) {
        capture("CollectionObject", item);
        value("ob", item.ob, "CollectionObject");
      }
      for (const CollectionChild &child : scene.master_collection->children) {
        capture("CollectionChild", child);
        value("collection", child.collection, "CollectionChild");
      }
    }
    for (const ViewLayer &layer : scene.view_layers) {
      capture("ViewLayer", layer);
      properties("id_properties", layer.id_properties);
      properties("system_properties", layer.system_properties);
      value("mat_override", layer.mat_override, "ViewLayer");
      value("world_override", layer.world_override, "ViewLayer");
      value("basact", layer.basact != nullptr, "ViewLayer");
      collections(layer, layer.layer_collections, scene.master_collection);
      for (const ViewLayerAOV &aov : layer.aovs) {
        capture("ViewLayerAOV", aov);
        value("active_aov", layer.active_aov == &aov, "ViewLayer");
      }
      for (const ViewLayerLightgroup &group : layer.lightgroups) {
        capture("ViewLayerLightgroup", group);
        value("active_lightgroup", layer.active_lightgroup == &group, "ViewLayer");
      }
      const Base *previous = nullptr;
      bool found = !layer.basact;
      for (const Base &base : layer.object_bases) {
        if (base.prev != previous) {
          invalid("Base", "prev", "previous_link", 0, 1);
          return;
        }
        previous = &base;
        found |= layer.basact == &base;
        value("basact", layer.basact == &base, "ViewLayer");
        value("object", base.object, "Base");
        value("base_orig", base.base_orig, "Base");
        capture("Base", base);
      }
      if (!found) {
        invalid("ViewLayer", "basact", "active_in_list", 0, 1);
      }
      if (previous != layer.object_bases.last()) {
        invalid("ViewLayer", "object_bases.last", "tail_link", 0, 1);
      }
    }
  }

  bool compare(const SceneSnapshot &other) const
  {
    if (fields.size() != other.fields.size() || values.size() != other.values.size()) {
      fprintf(stderr,
              "MIXAR_DEG_EVAL stage=scene result=mismatch scene_fields=%zu reference=%zu "
              "bytes=%zu reference_bytes=%zu\n",
              fields.size(),
              other.fields.size(),
              values.size(),
              other.values.size());
      return false;
    }
    for (size_t i = 0; i < fields.size(); ++i) {
      const Field &field = fields[i];
      const size_t end = i + 1 == fields.size() ? values.size() : fields[i + 1].offset;
      if (field.type != other.fields[i].type || field.name != other.fields[i].name ||
          field.offset != other.fields[i].offset ||
          memcmp(values.data() + field.offset,
                 other.values.data() + field.offset,
                 end - field.offset))
      {
        fprintf(stderr,
                "MIXAR_DEG_EVAL stage=scene result=mismatch struct=%.*s member=%.*s index=%zu\n",
                int(field.type.size()),
                field.type.data(),
                int(field.name.size()),
                field.name.data(),
                i);
        return false;
      }
    }
    return true;
  }
};
