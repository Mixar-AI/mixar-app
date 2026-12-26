/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* A refused explicit request is independent of the periodic timer. A
 * checkpoint completing in the meantime may reset that timer for minutes.
 * Never retain a Main, operator, path or window pointer across a file load. */
namespace snapshot {
struct AutosaveRetry {
  uint64_t generation = 0;
  double refused = 0;

  static constexpr double interval = 0.25;
  static constexpr double lifetime = 10.0;

  static double tick(uintptr_t, void *data)
  {
    auto &retry = *static_cast<AutosaveRetry *>(data);
    if (retry.generation != snapshot_generation || !G_MAIN) {
      return -1;
    }
    auto *wm = G_MAIN->wm.first();
    if (!wm || wm->file_saved) {
      return -1;
    }
    if (!autosave_compatible(wm) || autosave_blocked(wm)) {
      return interval;
    }
    Mixar_StallScope scope("autosave", "autosave_retry");
    char path[FILE_MAX];
    wm_autosave_location(path);
    const int ticket = native_start(G_MAIN, wm, path);
    if (ticket > 0) {
      wm_autosave_timer_begin(wm);
    }
    /* Zero is temporary backpressure. A permanent capture failure must
     * never escalate an asynchronous request into synchronous recovery. */
    if (ticket != 0) {
      return -1;
    }
    /* Charge only eligible, refused polls. A slow main loop or an outstanding
     * snapshot must not consume the retry budget. */
    retry.refused += interval;
    return retry.refused < lifetime ? interval : -1;
  }

  void schedule()
  {
    const uintptr_t key = uintptr_t(this);
    const bool pending = BLI_timer_is_registered(key);
    if (!pending || generation != snapshot_generation) {
      generation = snapshot_generation;
      refused = 0;
    }
    if (!pending) {
      BLI_timer_register(key, tick, this, nullptr, interval, false);
    }
  }

  void clear()
  {
    BLI_timer_unregister(uintptr_t(this));
  }
};
static AutosaveRetry autosave_retry;
}  // namespace snapshot
