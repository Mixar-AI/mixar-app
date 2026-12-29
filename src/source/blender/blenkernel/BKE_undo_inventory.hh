/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BKE_main.hh"
#include "BLI_task.hh"
#include "BLI_task_c.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

namespace blender {

/* Read both ends of each live Main list concurrently with the other lists.
 * Only the links are read here. Consume the result before any callbacks that
 * could change membership. No pointer from an older inventory is used. */
inline bool undo_inventory(Main *main, Vector<ID *> &result)
{
  const char *policy = std::getenv("MIXAR_UNDO_INVENTORY");
  const char *serial = std::getenv("MIXAR_UNDO_SERIAL");
  if ((policy && STREQ(policy, "0")) || (serial && STREQ(serial, "1")) ||
      !BLI_thread_is_main() || BLI_task_scheduler_num_threads() < 2)
  {
    return false;
  }
  const MainListsArray lists = BKE_main_lists_get(*main);
  struct Part {
    Vector<ID *> begin, end;
  };
  std::array<Part, INDEX_ID_MAX - 1> parts;
  threading::isolate_task([&] {
    threading::parallel_for(IndexRange(lists.size()), 1, [&](IndexRange range) {
      for (int64_t i : range) {
        ID *front = lists[i]->first();
        ID *back = lists[i]->last();
        while (front && back) {
          parts[i].begin.append(front);
          if (front == back) {
            break;
          }
          parts[i].end.append(back);
          front = static_cast<ID *>(front->next);
          if (front == back) {
            break;
          }
          back = static_cast<ID *>(back->prev);
        }
      }
    });
  });
  int64_t count = 0;
  for (const Part &part : parts) {
    count += part.begin.size() + part.end.size();
  }
  result.reserve(count);
  for (size_t i = parts.size(); i--;) {
    const Part &part = parts[i];
    result.extend(part.begin);
    for (int64_t j = part.end.size(); j--;) {
      result.append(part.end[j]);
    }
  }
  const char *check = std::getenv("MIXAR_UNDO_VERIFY");
  if (check && STREQ(check, "1")) {
    int64_t i = 0;
    bool same = true;
    ID *id;
    FOREACH_MAIN_ID_BEGIN (main, id) {
      same &= i < result.size() && result[i] == id;
      ++i;
    }
    FOREACH_MAIN_ID_END;
    same &= i == result.size();
    std::fprintf(stderr, "UNDO_INVENTORY result=%s\n", same ? "ok" : "mismatch");
    if (!same) {
      result.clear();
      return false;
    }
  }
  return true;
}

}  // namespace blender
