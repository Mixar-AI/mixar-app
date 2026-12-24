/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <atomic>
#include <memory>

namespace blender {

struct Main;
struct ReportList;
class BlendSnapshot;

bool BLO_snapshot_room();

/** Main thread only. No Main or ID pointers survive capture. */
std::shared_ptr<BlendSnapshot> BLO_snapshot_capture(
    Main *bmain,
    const char *filepath,
    int flags,
    ReportList *reports,
    bool &busy,
    bool native_recovery);

/** Dedicated worker only. Creates an exclusive staging file and removes it on failure.
 * The caller publishes the result with a same-directory rename. */
bool BLO_snapshot_write(BlendSnapshot &snapshot,
                        const char *staging,
                        const std::atomic<bool> &cancel,
                        const std::atomic<bool> &waiting);

}  // namespace blender
