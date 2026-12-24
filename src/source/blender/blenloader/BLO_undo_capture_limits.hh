/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside blender. Only the single Scene witness scales with population. */
namespace undo_encode {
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
