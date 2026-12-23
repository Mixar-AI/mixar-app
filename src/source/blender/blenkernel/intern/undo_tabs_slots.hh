/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender::undo_tabs {

/* Inverse of BKE_id_material_append for a single mesh user. An ordinary
 * pop also rewrites material indices on faces, which undo must not do.
 * Only remove the verified arrays from the byte proof. All indices, vertex
 * groups, attributes, modifier data and other DATA still have to match. */
struct SlotPatch {
  Object *object = nullptr;
  Mesh *mesh = nullptr;
  Material *material = nullptr;
  int old_size = 0, size = 0;
  uint64_t mesh_key = 0, object_key = 0, bits_key = 0, material_key = 0;

  template<class T> static int count(const char *bytes)
  {
    decltype(T::totcol) n;
    memcpy(&n, bytes + offsetof(T, totcol), sizeof(n));
    return n;
  }

  static bool changed(const ID &id, const char *x, const char *y)
  {
    return (id.id_type() == ID_OB && count<Object>(x) != count<Object>(y)) ||
           (id.id_type() == ID_ME && count<Mesh>(x) != count<Mesh>(y));
  }

  static bool array(
      const PropertySlice &slice, StrippedRun &run, uint64_t key, void *values, int64_t len)
  {
    WrittenBlock block{};
    for (int64_t at = slice.end; read_block(slice.stream, slice.header, at, block);
         at = block.data_at + block.len)
    {
      if (key && block.old == key) {
        if (block.sdna || block.nr != 1 || block.len != len ||
            (!run.ranges.empty() && run.ranges.back().end > at))
        {
          return false;
        }
        run.ranges.push_back({at, block.data_at + len, false});
        return slice.stream.read(block.data_at, values, len);
      }
    }
    return false;
  }

  template<class T>
  bool extract(T &owner,
               const char *x,
               const char *y,
               const PropertySlice &before,
               const PropertySlice &after,
               StrippedRun &a,
               StrippedRun &b)
  {
    const int from = count<T>(x), to = count<T>(y);
    if (owner.id.override_library || !owner.mat || from != owner.totcol || from <= 0 || to <= 0 ||
        from > 32767 || to > 32767 || std::abs(to - from) != 1 ||
        (old_size && (from != old_size || to != size)))
    {
      return false;
    }
    size = to;
    old_size = from;
    auto get =
        [&](size_t at, const void *live, uint64_t &target, void *src, void *dst, int stride) {
          uint64_t key;
          memcpy(&key, x + at, 8);
          memcpy(&target, y + at, 8);
          return live && bindings.matches(owner.id.session_uid, key, uint64_t(live)) &&
                 array(before, a, key, src, from * stride) &&
                 array(after, b, target, dst, to * stride) && !memcmp(live, src, from * stride);
        };
    std::vector<uint64_t> slots(from), dest(to);
    if constexpr (std::is_same_v<T, Mesh>) {
      if (mesh || !get(offsetof(Mesh, mat), owner.mat, mesh_key, slots.data(), dest.data(), 8) ||
          !std::equal(slots.begin(), slots.begin() + std::min(from, to), dest.begin()))
      {
        return false;
      }
      mesh = &owner;
      material_key = from > to ? slots.back() : dest.back();
      return material_key != 0;
    }
    else {
      std::vector<char> bits(from), other(to);
      if (object || owner.type != OB_MESH || owner.actcol > to ||
          !get(offsetof(Object, mat), owner.mat, object_key, slots.data(), dest.data(), 8) ||
          !get(offsetof(Object, matbits), owner.matbits, bits_key, bits.data(), other.data(), 1))
      {
        return false;
      }
      auto empty = [](const auto &items) {
        return std::all_of(items.begin(), items.end(), [](auto x) { return x == 0; });
      };
      object = &owner;
      return empty(slots) && empty(dest) && empty(bits) && empty(other);
    }
  }

  bool strip(ID &id,
             const char *x,
             const char *y,
             const PropertySlice &before,
             const PropertySlice &after,
             StrippedRun &a,
             StrippedRun &b)
  {
    auto patch = [&](auto &owner) {
      using T = std::remove_reference_t<decltype(owner)>;
      if (!extract(owner, x, y, before, after, a, b) ||
          !strip_pair(before, after, sizeof(T), a, b))
      {
        return false;
      }
      char *dst = b.head.data() + after.header;
      memcpy(dst + offsetof(T, mat), x + offsetof(T, mat), 8);
      memcpy(dst + offsetof(T, totcol), x + offsetof(T, totcol), sizeof(T::totcol));
      if constexpr (std::is_same_v<T, Object>) {
        memcpy(dst + offsetof(T, matbits), x + offsetof(T, matbits), 8);
      }
      return true;
    };
    return id.id_type() == ID_OB ? patch(*id_cast<Object *>(&id)) : patch(*id_cast<Mesh *>(&id));
  }

  bool validate(Main &main, PropertyPlan &properties)
  {
    if (bindings.count > 65533 || !object || !mesh || main.relations ||
        object->data != &mesh->id)
    {
      return false;
    }
    ID *id;
    FOREACH_MAIN_ID_BEGIN (&main, id) {
      if (id->id_type() == ID_OB && id != &object->id && id_cast<Object *>(id)->data == &mesh->id)
      {
        return false;
      }
      if (material_key == uint64_t(id) && id->id_type() == ID_MA && !ID_IS_LINKED(id) &&
          !id->override_library && id->us > 0 &&
          BKE_undo_owner_map_lookup(g_partial.reuse.live_map, id->session_uid) == g_partial.tab)
      {
        material = id_cast<Material *>(id);
      }
    }
    FOREACH_MAIN_ID_END;
    if (!material) {
      return false;
    }
    properties.links.add(material_key, 0);
    properties.link_paths.try_emplace(material_key, "Mesh.mat");
    return true;
  }

  void publish()
  {
    if (!size) {
      return;
    }
    auto *slots = MEM_new_array_zeroed<Material *>(size, "undo mesh slots");
    auto *overrides = MEM_new_array_zeroed<Material *>(size, "undo object slots");
    auto *bits = MEM_new_array_zeroed<char>(size, "undo object flags");
    memcpy(slots, mesh->mat, 8 * std::min(size, old_size));
    if (size > old_size) {
      slots[old_size] = material;
      id_us_plus(&material->id);
    }
    else {
      id_us_min(&material->id);
    }
    for (ID *id : {&object->id, &mesh->id}) {
      BKE_libblock_free_data_py(id);
      id->py_instance = nullptr;
    }
    MEM_delete(mesh->mat);
    MEM_delete(object->mat);
    MEM_delete(object->matbits);
    mesh->mat = slots;
    object->mat = overrides;
    object->matbits = bits;
    mesh->totcol = short(size);
    object->totcol = size;
    bindings.put(mesh->id.session_uid, mesh_key, uint64_t(slots));
    bindings.put(object->id.session_uid, object_key, uint64_t(overrides));
    bindings.put(object->id.session_uid, bits_key, uint64_t(bits));
  }
};

}  // namespace blender::undo_tabs
