/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender::undo_tabs {

/* AttributeStorage::blend_write emits name, optional inline data, descriptor.
 * Accept only the native shared position array. Matching its name block and
 * actual live span rules out an unrelated attribute aliasing the same pin.
 * Both memfiles remain alive through commit. Never follow serialized pointers. */
struct PositionPatch {
  Mesh *mesh;
  bke::Attribute *attribute;
  const void *data;
  const ImplicitSharingInfo *sharing;
  int64_t count;

  static bool stage(std::vector<PositionPatch> &out,
                    Mesh &mesh,
                    const IdStream &stream,
                    const WrittenBlock &name,
                    const MemFile &target,
                    const char *a,
                    const char *b)
  {
    constexpr char key[] = "position";
    char label[sizeof(key)];
    if (!target.shared_storage || name.len < int64_t(sizeof(key)) || name.len > 16 ||
        !stream.read(name.data_at, label, sizeof(label)) || memcmp(label, key, sizeof(key)) ||
        memcmp(a + offsetof(AttributeArray, size),
               b + offsetof(AttributeArray, size),
               sizeof(AttributeArray) - offsetof(AttributeArray, size)))
    {
      return false;
    }
    bke::Attribute *attr = mesh.attribute_storage.wrap().lookup(key);
    if (!attr || name.old != uint64_t(attr->name().c_str())) {
      return false;
    }
    const auto &positions = mesh.vert_positions();
    AttributeArray live{}, dest{};
    memcpy(&live, a, sizeof(live));
    memcpy(&dest, b, sizeof(dest));
    if (positions.is_empty() || live.data != positions.data() || live.size != positions.size() ||
        live.is_single || !dest.sharing_info || !dest.data)
    {
      return false;
    }
    const auto &pins = *target.shared_storage;
    const auto *pin = pins.sharing_info_by_address_id.lookup_ptr(uint64_t(dest.data));
    if (!pin || pin->data != dest.data ||
        uint64_t(pin->sharing_info) != uint64_t(dest.sharing_info) ||
        pins.size_by_address_id.lookup_default(uint64_t(dest.data), SIZE_MAX) !=
            size_t(positions.size()) * sizeof(*positions.data()))
    {
      return false;
    }
    out.push_back({&mesh, attr, pin->data, pin->sharing_info, dest.size});
    return true;
  }

  void publish() const
  {
    BKE_libblock_free_data_py(&mesh->id);
    mesh->id.py_instance = nullptr;
    sharing->add_user();
    attribute->assign_data(
        bke::Attribute::ArrayData{const_cast<void *>(data), count, ImplicitSharingPtr<>(sharing)});
    mesh->tag_positions_changed();
    BKE_mesh_batch_cache_dirty_tag(mesh, BKE_MESH_BATCH_DIRTY_ALL);
  }
};

}  // namespace blender::undo_tabs
