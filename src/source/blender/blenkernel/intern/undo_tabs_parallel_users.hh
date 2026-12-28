/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {

/* Stable in-place publication keeps Main membership through editor refresh.
 * The local writer inventory includes UI and never-undo IDs. Each worker
 * initializes disjoint owners and reads only their own links. All target
 * updates and generic callbacks stay ordered after the join. */
static bool undo_tabs_parallel_users(Main *main)
{
  const Span<ID *> ids = undo_tabs_user_inventory();
  const char *policy = std::getenv("MIXAR_UNDO_WALK");
  if (ids.size() < 2048 || (!main->libraries.is_empty() && !undo_tabs_verified_libraries()) ||
      main->relations || (policy && STREQ(policy, "0")) || BLI_task_scheduler_num_threads() < 2)
  {
    return false;
  }
  constexpr int64_t tile = 512;
  Array<UndoUserFold> parts((ids.size() + tile - 1) / tile);
  threading::isolate_task([&] {
    threading::parallel_for(parts.index_range(), 1, [&](IndexRange range) {
      for (const int64_t i : range) {
        UndoUserFold &part = parts[i];
        part.counted.reserve(tile);
        for (ID *id : ids.drop_front(i * tile).take_front(std::min(tile, ids.size() - i * tile))) {
          part.begin(id);
          if ((id->tag & ID_TAG_NO_USER_REFCOUNT) || ID_IS_LINKED(id) ||
              !UndoTopology::plain_links<true>(id, [&](void *target) {
                if (target) {
                  part.counted.append(static_cast<ID *>(target));
                }
              }))
          {
            part.other.append(id);
          }
        }
      }
    });
  });
  UndoUserFold generic;
  for (UndoUserFold &part : parts) {
    for (ID *target : part.counted) {
      id_us_plus_no_lib(target);
    }
    generic.other.extend(part.other);
  }
  generic.finish(main);
  if (UndoProfile::enabled()) {
    std::fprintf(stderr, "UNDO_PROFILE parallel_users=%lld\n", static_cast<long long>(ids.size()));
  }
  return true;
}

}  // namespace blender
