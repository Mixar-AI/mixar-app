/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BKE_mixar_task_mesh.hh"

#include <cstring>

#include "BKE_attribute.hh"
#include "BKE_mesh.hh"
#include "BKE_mesh_types.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BLI_math_matrix.hh"
#include "BLI_mixar_task_changes.hh"
#include "DNA_ID.h"
#include "DNA_mesh_types.h"

namespace {
bool admit_change(blender::mixar::parallel::NativeHandle handle) {
  using namespace blender::mixar::parallel;
  // Standalone native callers own publication. A task journal must never be
  // bypassed, including after an earlier legacy record overflowed it.
  return !TaskChangeScope::current() ||
         TaskChangeScope::try_record(handle, GeometryChange);
}
bool supported(const ID *id) {
  if (!id || GS(id->name) != ID_ME) {
    return false;
  }
  const Mesh *mesh = reinterpret_cast<const Mesh *>(id);
  return mesh->runtime && !mesh->runtime->edit_mesh && !mesh->key;
}
} // namespace

MixarMeshMutationResult
BKE_mixar_task_mesh_info(blender::mixar::parallel::NativeHandle handle,
                         uint64_t epoch, MixarMeshInfo &info) {
  using namespace blender::mixar::parallel;
  NativeAccess access(BKE_mixar_task_access_registry(), epoch,
                      {{handle.resource, AccessMode::Read}});
  if (!access) {
    return {access.status(), false, 0};
  }
  const ID *id = static_cast<const ID *>(access.read(handle));
  if (!supported(id)) {
    return {access.status(), false, 0};
  }
  const Mesh *mesh = reinterpret_cast<const Mesh *>(id);
  info.name = id->name + 2;
  info.vertices = mesh->verts_num;
  return {access.status(), true, mesh->verts_num};
}

MixarMeshMutationResult BKE_mixar_task_mesh_translate(
    const blender::mixar::parallel::NativeHandle handle, const uint64_t epoch,
    const blender::float3 &translation) {
  using namespace blender::mixar::parallel;
  NativeAccess access(BKE_mixar_task_access_registry(), epoch,
                      {{handle.resource, AccessMode::Write}});
  if (!access) {
    return {access.status(), false, 0};
  }
  ID *id = static_cast<ID *>(access.write(handle));
  if (!supported(id)) {
    return {access.status(), false, 0};
  }
  Mesh *mesh = reinterpret_cast<Mesh *>(id);
  /* Acquires unique backing storage if geometry is implicitly shared. Each
   * operation's loop runs on its calling thread; no internal worker pool can
   * masquerade as overlap between independent task operations in diagnostics.
   */
  if (!admit_change(handle)) {
    return {access.status(), true, mesh->verts_num, true, false};
  }
  for (blender::float3 &position : mesh->vert_positions_for_write()) {
    position += translation;
  }
  mesh->tag_positions_changed_uniformly();
  return {access.status(), true, mesh->verts_num};
}

MixarMeshMutationResult BKE_mixar_task_mesh_positions_get(
    const blender::mixar::parallel::NativeHandle handle, const uint64_t epoch,
    blender::MutableSpan<float> destination) {
  using namespace blender::mixar::parallel;
  NativeAccess access(BKE_mixar_task_access_registry(), epoch,
                      {{handle.resource, AccessMode::Read}});
  if (!access) {
    return {access.status(), false, 0};
  }
  const ID *id = static_cast<const ID *>(access.read(handle));
  if (!supported(id)) {
    return {access.status(), false, 0};
  }
  const Mesh *mesh = reinterpret_cast<const Mesh *>(id);
  if (destination.size() != int64_t(mesh->verts_num) * 3) {
    return {access.status(), true, mesh->verts_num, false};
  }
  static_assert(sizeof(blender::float3) == 3 * sizeof(float));
  if (!destination.is_empty()) {
    std::memcpy(destination.data(), mesh->vert_positions().data(),
                destination.size_in_bytes());
  }
  return {access.status(), true, mesh->verts_num};
}

MixarMeshMutationResult BKE_mixar_task_mesh_positions_set(
    const blender::mixar::parallel::NativeHandle handle, const uint64_t epoch,
    blender::Span<float> source) {
  using namespace blender::mixar::parallel;
  NativeAccess access(BKE_mixar_task_access_registry(), epoch,
                      {{handle.resource, AccessMode::Write}});
  if (!access) {
    return {access.status(), false, 0};
  }
  ID *id = static_cast<ID *>(access.write(handle));
  if (!supported(id)) {
    return {access.status(), false, 0};
  }
  Mesh *mesh = reinterpret_cast<Mesh *>(id);
  if (source.size() != int64_t(mesh->verts_num) * 3) {
    return {access.status(), true, mesh->verts_num, false};
  }
  if (!source.is_empty()) {
    if (!admit_change(handle)) {
      return {access.status(), true, mesh->verts_num, true, false};
    }
    std::memcpy(mesh->vert_positions_for_write().data(), source.data(),
                source.size_in_bytes());
    mesh->tag_positions_changed();
  }
  return {access.status(), true, mesh->verts_num};
}

MixarMeshMutationResult BKE_mixar_task_mesh_transform(
    const blender::mixar::parallel::NativeHandle handle, const uint64_t epoch,
    const blender::float4x4 &matrix) {
  using namespace blender::mixar::parallel;
  NativeAccess access(BKE_mixar_task_access_registry(), epoch,
                      {{handle.resource, AccessMode::Write}});
  if (!access) {
    return {access.status(), false, 0};
  }
  ID *id = static_cast<ID *>(access.write(handle));
  if (!supported(id)) {
    return {access.status(), false, 0};
  }
  Mesh *mesh = reinterpret_cast<Mesh *>(id);
  // Match bke::mesh_transform, excluding shape keys as required by supported().
  // Native position work stays on this script's thread, including in probes.
  if (!admit_change(handle)) {
    return {access.status(), true, mesh->verts_num, true, false};
  }
  blender::math::transform_points(matrix, mesh->vert_positions_for_write(),
                                  false);
  // The position mutation is complete. Invalidate caches before any later
  // attribute allocation can fail; Main still publishes partial outcomes.
  mesh->tag_positions_changed();
  auto attributes = mesh->attributes_for_write();
  blender::bke::transform_custom_normal_attribute(matrix, attributes);
  return {access.status(), true, mesh->verts_num};
}

MixarMeshMutationResult BKE_mixar_task_mesh_vertex(
    const blender::mixar::parallel::NativeHandle handle, const uint64_t epoch,
    int64_t &index, blender::float3 &values, const bool write,
    const bool compare, const blender::float3 &baseline, const int component,
    bool &index_valid, bool &snapshot_match) {
  using namespace blender::mixar::parallel;
  index_valid = snapshot_match = false;
  NativeAccess access(
      BKE_mixar_task_access_registry(), epoch,
      {{handle.resource, write ? AccessMode::Write : AccessMode::Read}});
  if (!access) {
    return {access.status(), false, 0};
  }
  const ID *id = static_cast<const ID *>(write ? access.write(handle)
                                               : access.read(handle));
  if (!supported(id)) {
    return {access.status(), false, 0};
  }
  const Mesh *mesh = reinterpret_cast<const Mesh *>(id);
  if (index < 0) {
    index += mesh->verts_num;
  }
  index_valid =
      index >= 0 && index < mesh->verts_num && component >= -1 && component < 3;
  if (!index_valid) {
    return {access.status(), true, mesh->verts_num};
  }
  const blender::float3 before = mesh->vert_positions()[index];
  snapshot_match = true;
  for (int i = 0; compare && i < 3; ++i) {
    if ((component == -1 || component == i) && before[i] != baseline[i]) {
      snapshot_match = false;
    }
  }
  if (write && snapshot_match) {
    auto *mutable_mesh = const_cast<Mesh *>(mesh);
    if (!admit_change(handle)) {
      return {access.status(), true, mesh->verts_num, true, false};
    }
    blender::float3 &position = mutable_mesh->vert_positions_for_write()[index];
    for (int i = 0; i < 3; ++i) {
      if (component == -1 || component == i) {
        position[i] = values[i];
      }
    }
    values = position;
    mutable_mesh->tag_positions_changed();
  } else {
    values = before;
  }
  return {access.status(), true, mesh->verts_num};
}
