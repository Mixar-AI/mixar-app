/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside blender. Only the single Scene witness scales with population. */
namespace undo_encode {
/* Mesh pins are charged for faces_num entries. The raw writer includes
 * the end offset. Require the saved Mesh itself to identify the array
 * and its length before accepting that one additional element. */
template<class MeshDNA>
bool face_sentinel(const char *body, size_t length, uint64_t key, size_t bytes, size_t estimate)
{
  if constexpr (requires(MeshDNA m) { m.faces_num; m.face_offset_indices; }) {
    if (length >= sizeof(MeshDNA) && bytes >= sizeof(int) && estimate == bytes - sizeof(int)) {
      int faces;
      const int *offsets;
      memcpy(&faces, body + offsetof(MeshDNA, faces_num), sizeof(faces));
      memcpy(&offsets, body + offsetof(MeshDNA, face_offset_indices), sizeof(offsets));
      return faces > 0 && size_t(faces) * sizeof(int) == estimate && uint64_t(offsets) == key;
    }
  }
  return false;
}

constexpr size_t run_limit(size_t scene_ids = 0)
{
  return (8u << 20) + 256 * scene_ids;
}

inline thread_local size_t restored_limit = run_limit();

struct CaptureLimit {
  const size_t previous = restored_limit;

  explicit CaptureLimit(size_t scene_ids)
  {
    /* The brush witness outlives the read and is outside the undo budget.
     * Cap its writer at 40 MiB even for arbitrarily large populations. */
    constexpr size_t max_ids = 128u << 10;
    restored_limit = run_limit(scene_ids < max_ids ? scene_ids : max_ids);
  }

  ~CaptureLimit()
  {
    restored_limit = previous;
  }
};
}  // namespace undo_encode
