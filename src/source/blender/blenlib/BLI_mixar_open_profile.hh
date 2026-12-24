/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_time.hh"

namespace blender::mixar_open {

/* Only the thread running WM_main enables collection. Workers never publish
 * to it. Keep the storage independent of WM so BLI, BLO and GPU can contribute
 * without callbacks or a dependency on the editor. Timings can overlap. */
enum Phase {
  Read,
  Setup,
  Prepare,
  Reuse,
  Remap,
  FreeOld,
  AfterSetup,
  Background,
  Refcounts,
  Overrides,
  Header,
  AheadInput,
  AheadWait,
  Blocks,
  ZstdSerial,
  ZstdBatch,
  Version,
  Link,
  PostLink,
  Evaluation,
  View,
  Sync,
  ExtractWait,
  GLUpload,
  Count,
};
inline constexpr const char *names[Count] = {
    "read",
    "setup",
    "prepare",
    "reuse",
    "remap",
    "free_old",
    "after_setup",
    "background",
    "refcounts",
    "overrides",
    "header_dna",
    "ahead_input",
    "ahead_wait",
    "blocks_direct",
    "zstd_single",
    "zstd_batch",
    "version",
    "link",
    "postlink",
    "evaluation",
    "view",
    "sync",
    "extract_wait",
    "gl_upload",
};
struct Profile {
  bool enabled = false;
  bool pending_view = false;
  bool in_view = false;
  bool recorded = false;
  double seconds[Count] = {};
};
inline thread_local Profile profile;

/* One-shot permission for the outer document descriptor only. Consumed
 * before any library reads, even when the outer file is uncompressed. */
inline thread_local bool document_requested = false;
inline thread_local bool opening_document = false;
struct DocumentRead {
  explicit DocumentRead(bool enabled) { document_requested = enabled; }
  ~DocumentRead() { document_requested = false; }
};

class Timer {
  Phase phase_;
  double start_;
  bool active_;

 public:
  explicit Timer(Phase phase, bool enabled = true)
      : phase_(phase), active_(enabled && profile.enabled)
  {
    if (active_) {
      start_ = BLI_time_now_seconds();
    }
  }
  void next(Phase phase)
  {
    if (active_) {
      const double now = BLI_time_now_seconds();
      profile.seconds[phase_] += now - start_;
      phase_ = phase;
      start_ = now;
    }
  }
  void finish()
  {
    if (active_) {
      profile.seconds[phase_] += BLI_time_now_seconds() - start_;
      profile.recorded = true;
      active_ = false;
    }
  }
  ~Timer()
  {
    finish();
  }
};

class FirstView {
  const bool active_ = profile.pending_view && !profile.in_view;
  Timer timer_{View, active_};

 public:
  FirstView()
  {
    if (active_) {
      profile.pending_view = false;
      profile.in_view = true;
    }
  }
  ~FirstView()
  {
    if (active_) {
      profile.in_view = false;
    }
  }
};

}  // namespace blender::mixar_open
