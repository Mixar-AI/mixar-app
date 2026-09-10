/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLI_math_matrix_types.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_mixar_native_access.hh"
#include "BLI_span.hh"
#include <string>

struct MixarMeshMutationResult {
  blender::mixar::parallel::NativeAdmissionStatus admission;
  bool valid_mesh;
  int vertices;
  bool size_match = true;
  bool journal_admitted = true;
};

/** Owned metadata only: no scene pointers survive the native read scope. */
struct MixarMeshInfo {
  std::string name;
  int vertices = 0;
};
MixarMeshMutationResult
BKE_mixar_task_mesh_info(blender::mixar::parallel::NativeHandle handle,
                         uint64_t epoch, MixarMeshInfo &info);

/** Cooperative native leaf operation. No Python or context access. Conflicts
 * return without mutation or retained ownership. Caller owns the surrounding
 * execution epoch; ordinary native writers/evaluation must be excluded until
 * their access paths participate. Depsgraph notification belongs to dispatch,
 * after this operation releases its lease and lifetime pin. An installed task
 * journal must admit the owner before mutation. Without a task journal, the
 * native caller remains responsible for publishing changes explicitly. */
MixarMeshMutationResult
BKE_mixar_task_mesh_translate(blender::mixar::parallel::NativeHandle handle,
                              uint64_t epoch,
                              const blender::float3 &translation);

/** Flat XYZ transfers use caller-owned native memory. Size is validated while
 * ownership is held, before any data is copied. No Python buffer may alias the
 * input/output memory during this operation. */
MixarMeshMutationResult
BKE_mixar_task_mesh_positions_get(blender::mixar::parallel::NativeHandle handle,
                                  uint64_t epoch,
                                  blender::MutableSpan<float> destination);
MixarMeshMutationResult
BKE_mixar_task_mesh_positions_set(blender::mixar::parallel::NativeHandle handle,
                                  uint64_t epoch, blender::Span<float> source);

/** Same vertex/custom-normal behavior as Mesh.transform, under one mesh lease.
 * Position work runs on the caller, without an internal worker pool. */
MixarMeshMutationResult
BKE_mixar_task_mesh_transform(blender::mixar::parallel::NativeHandle handle,
                              uint64_t epoch, const blender::float4x4 &matrix);

/** Indexed coordinate access; index is a logical address, never a native
 * pointer. A negative input index is normalized under the same lease as the
 * read/write. index_valid/snapshot_match are false on bounds/CAS failure,
 * without mutation. */
MixarMeshMutationResult
BKE_mixar_task_mesh_vertex(blender::mixar::parallel::NativeHandle handle,
                           uint64_t epoch, int64_t &index,
                           blender::float3 &values, bool write, bool compare,
                           const blender::float3 &baseline, int component,
                           bool &index_valid, bool &snapshot_match);
