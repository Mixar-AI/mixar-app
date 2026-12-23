/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private implementation included by writefile.cc after the ordinary disk writer. */
#include "BLI_implicit_sharing_ptr.hh"
#include "BLO_snapshot.hh"

#include <atomic>
#include <chrono>
#include <thread>
#include <system_error>
#include <vector>
#ifndef WIN32
#  include <sys/stat.h>
#endif
#ifdef __APPLE__
#  include <pthread.h>
#elif defined(__linux__)
#  include <sys/resource.h>
#endif

namespace blender {

bool BLO_snapshot_room()
{
  return BlendSnapshot::room();
}

std::shared_ptr<BlendSnapshot> BLO_snapshot_capture(
    Main *bmain,
    const char *filepath,
    const int flags,
    ReportList *reports,
    bool &busy,
    const bool native_recovery)
{
  BLI_assert(BLI_thread_is_main());
  if ((flags & G_FILE_ASSET_EDIT_FILE) && !bmain->is_asset_edit_file) {
    return {};
  }
  auto snapshot = std::make_shared<BlendSnapshot>();
  snapshot->native_recovery = native_recovery;
  if (sizeof(void *) == 8 && SYSTEM_SUPPORTS_WRITING_FILE_VERSION_1 &&
      !USER_DEVELOPER_TOOL_TEST(&U, write_legacy_blend_file_format))
  {
    snapshot->remap = std::make_unique<SnapshotRemap>();
  }
  if (!snapshot_valid(*bmain)) {
    BKE_report(reports, RPT_ERROR, "Failed to write blendfile");
    return {};
  }
  if (write_file_handle(
          bmain, snapshot.get(), filepath, nullptr, nullptr, flags, false, nullptr, nullptr))
  {
    busy = snapshot->full;
    if (busy) {
      BlendSnapshot::previous_size = BlendSnapshot::overlap_limit;
    }
    return {};
  }
  BlendSnapshot::previous_size = snapshot->charged;
  CLOG_INFO(&LOG,
            "Snapshot: %zu copied, %zu geometry pinned, %zu packed pinned, %llu live, remap=%s",
            snapshot->copied,
            snapshot->geometry,
            snapshot->pinned - snapshot->geometry,
            static_cast<unsigned long long>(BlendSnapshot::resident.load()),
            snapshot->remap ? "worker" : "legacy");
  return snapshot;
}

#include "snapshot_frames.hh"

static bool snapshot_compress(BlendSnapshot &snapshot,
                              const int fd,
                              const std::atomic<bool> &cancel,
                              const std::atomic<bool> &waiting)
{
  SnapshotFrames frames(snapshot, cancel, waiting);
  return frames.write([fd](const void *data, const size_t len) {
    return len <= INT_MAX && ::write(fd, data, uint32_t(len)) == int(len);
  });
}

/* Recovery compares native autosave mtime with job arrivals. An import during
 * compression must still be adopted when this earlier document is recovered. */
static bool snapshot_set_time(const int fd, const int64_t ns)
{
#ifdef WIN32
  ULARGE_INTEGER ticks;
  ticks.QuadPart = uint64_t(ns / 100) + 116444736000000000ULL;
  const FILETIME time = {ticks.LowPart, ticks.HighPart};
  return SetFileTime(reinterpret_cast<HANDLE>(_get_osfhandle(fd)), nullptr, nullptr, &time) != 0;
#else
  const timespec times[2] = {{0, UTIME_OMIT}, {time_t(ns / 1000000000), long(ns % 1000000000)}};
  return futimens(fd, times) == 0;
#endif
}

bool BLO_snapshot_write(BlendSnapshot &snapshot,
                        const char *staging,
                        const std::atomic<bool> &cancel,
                        const std::atomic<bool> &waiting)
{
  BlendSaveProfile phases("snapshot_worker");
  const int fd = BLI_open(staging, O_BINARY | O_WRONLY | O_CREAT | O_EXCL, 0600);
  if (fd == -1) {
    return false;
  }
  bool ok = false;
  try {
    ok = snapshot.flatten(&cancel);
    phases.mark("open_flatten");
    ok = ok && (!snapshot.remap || snapshot.remap->apply(snapshot, &cancel));
    snapshot.remap.reset();
    phases.mark("remap");
    ok = ok && snapshot_compress(snapshot, fd, cancel, waiting) && !cancel.load();
    phases.mark("compress_write");
    ok = ok && snapshot_set_time(fd, snapshot.captured_ns);
  }
  catch (const std::exception &) {
    ok = false;
  }
#ifdef WIN32
  ok = ok && _commit(fd) == 0;
#else
  ok = ok && fsync(fd) == 0;
#endif
  const int closed = ::close(fd);
  phases.mark("sync_close");
  if (closed != 0 || !ok) {
    BLI_delete(staging, false, false);
    return false;
  }
  return true;
}

}  // namespace blender
