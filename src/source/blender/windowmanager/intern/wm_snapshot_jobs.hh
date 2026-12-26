/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside namespace blender by wm_files.cc. All bookkeeping is main-thread only.
 * A persistent BLI timer owns each job, including across Main replacement. Its destructor
 * joins at BLI_timer_free before Blender tears down Main, allocators and logging. */
namespace snapshot {

struct Job {
  int ticket;
  uint64_t generation;
  std::string staging;
  std::string destination; /* Native recovery only. Python owns publication otherwise. */
  std::thread thread;
  std::atomic<int> result{0};
  std::atomic<bool> cancel{false};
  std::atomic<bool> waiting{false};
  bool claimed = false;
  bool released = false;
  double ready_at = 0;
};

static std::vector<Job *> jobs;
static double waiting_until = 0;
static int next_ticket = 0;
static constexpr size_t max_jobs =
    8; /* Secondary bound on thread handles, even for empty scenes. */

static void release(uintptr_t /*uuid*/, void *data)
{
  Job *job = static_cast<Job *>(data);
  jobs.erase(std::find(jobs.begin(), jobs.end(), job));
  if (job->thread.joinable()) {
    job->waiting.store(true);
    job->thread.join();
  }
  if (!job->claimed && job->result.load() == 1) {
    BLI_delete(job->staging.c_str(), false, false);
  }
  delete job;
}

static bool publish(Job &job)
{
  if (job.generation != snapshot_generation || job.cancel.load() || job.result.load() != 1) {
    return false;
  }
  job.claimed = !BLI_is_dir(job.destination.c_str()) &&
                BLI_rename_overwrite(job.staging.c_str(), job.destination.c_str()) == 0;
  if (job.claimed) {
    /* Match BLO_write_file_impl's Windows crash-restart path. */
    STRNCPY(G.filepath_last_blend, job.destination.c_str());
  }
  return job.claimed;
}

/* Revoke publication even if the worker finished between events. Its timer
 * owns the thread and staging path until the final result or teardown. */
static void cancel_job(Job &job)
{
  job.cancel.store(true);
  job.released = true;
}

static void interrupt(wmWindowManager *wm)
{
  for (Job *job : jobs) {
    if (!job->destination.empty() && !job->released) {
      cancel_job(*job);
      if (wm) {
        /* A Save Copy or failed save must not lose an autosave interval. */
        wm_autosave_timer_begin_ex(wm, 0.25);
      }
    }
  }
}

static double finish(uintptr_t /*uuid*/, void *data)
{
  Job &job = *static_cast<Job *>(data);
  const int result = job.result.load();
  if (!result) {
    return 0.1;
  }
  if (job.released) {
    return -1;
  }
  if (job.destination.empty()) {
    /* The persistent Python timer calls WM_snapshot_poll even after a file load. */
    for (const Job *earlier : jobs) {
      if (earlier == &job) {
        break;
      }
      /* A claimed head may still be hashing or waiting for manifest fsync. */
      if (earlier->destination.empty() && !earlier->released) {
        job.ready_at = 0;
        return 0.25;
      }
    }
    if (!job.ready_at) {
      job.ready_at = BLI_time_now_seconds();
    }
    /* A caller removed during script reload must not starve all future autosaves. */
    return BLI_time_now_seconds() - job.ready_at > 600 ? -1 : 0.25;
  }
  job.released = true;
  if (job.generation != snapshot_generation || publish(job)) {
    return -1;
  }
  if (wmWindowManager *wm = G_MAIN->wm.first()) {
    BKE_report(&wm->runtime->reports, RPT_ERROR, "Failed to write blendfile");
    WM_report_banner_show(wm, nullptr);
    wm_autosave_timer_begin_ex(wm, 30.0);
  }
  return -1;
}

/* Timers may run after the whole input queue was consumed. Require two recent
 * stable samples for unattended captures. No polling while no save is due. */
static double quiet_deadline = -1;
static uint64_t quiet_generation = 0;
static bool quiet(wmWindowManager *wm)
{
  struct Input {
    int window = 0;
    int x = 0;
    int y = 0;
    uint64_t press = 0;
    bool operator==(const Input &) const = default;
  };
  static Input previous;
  static double observed = -1;
  static double changed = -1;
  const double now = BLI_time_now_seconds();
  /* Anchor to the first refusal, including the native grace tick. Slow
   * loops and repeated input samples must never extend this deadline. */
  if (quiet_generation != snapshot_generation || quiet_deadline < 0) {
    quiet_generation = snapshot_generation;
    quiet_deadline = now + 1.25;
  }
  Input input;
  for (wmWindow &win : wm->windows) {
    if (win.active && win.runtime->eventstate) {
      const wmEvent &state = *win.runtime->eventstate;
      input = {win.winid, state.xy[0], state.xy[1], win.runtime->eventstate_prev_press_time_ms};
      break;
    }
  }
  if (observed < 0 || now - observed > 3.0 || input != previous) {
    changed = now;
    previous = input;
  }
  observed = now;
  return now >= quiet_deadline || now - changed >= 0.15;
}

/* A modal handler lives between main-thread events. Its presence says
 * nothing about concurrent writers. Never capture across a save, a live
 * transform/stroke, or jobs which can modify original IDs (even a preview
 * compositor can allocate the Viewer in G_MAIN). Check all scenes. */
static bool unsafe(wmWindowManager *wm)
{
  if (save_depth || wm->runtime->is_interface_locked || (G.moving & ~G_TRANSFORM_WM)) {
    return true;
  }
  for (const eWM_JobType type : {WM_JOB_TYPE_RENDER,
                                 /* Icon preview jobs can write rects or free an ID preview. */
                                 WM_JOB_TYPE_RENDER_PREVIEW,
                                 WM_JOB_TYPE_COMPOSITE,
                                 WM_JOB_TYPE_OBJECT_BAKE,
                                 WM_JOB_TYPE_OBJECT_BAKE_TEXTURE,
                                 WM_JOB_TYPE_LIGHT_BAKE,
                                 WM_JOB_TYPE_DPAINT_BAKE,
                                 WM_JOB_TYPE_POINTCACHE,
                                 WM_JOB_TYPE_OBJECT_SIM_OCEAN,
                                 WM_JOB_TYPE_OBJECT_SIM_FLUID,
                                 WM_JOB_TYPE_CALCULATE_SIMULATION_NODES,
                                 WM_JOB_TYPE_BAKE_GEOMETRY_NODES})
  {
    if (WM_jobs_has_running(wm, nullptr, type)) {
      return true;
    }
  }
  /* Deferred thumbnails usually belong only to the asset browser.
   * The main thread sets PRV_RENDERING before queuing the worker and
   * clears it after completion. Do not inspect mutable rects or sizes. */
  if (WM_jobs_has_running(wm, nullptr, WM_JOB_TYPE_LOAD_PREVIEW)) {
    for (ID &id : MainAllIDsIterator(*G_MAIN)) {
      if (const PreviewImage *preview = BKE_previewimg_id_get(&id)) {
        for (int i = 0; i < NUM_ICON_SIZES; ++i) {
          if (BKE_previewimg_is_rendering(preview, i)) {
            return true;
          }
        }
      }
    }
  }
  for (Scene &scene : G_MAIN->scenes) {
    bool painting = false;
    if (scene.toolsettings) {
      BKE_paint_settings_foreach_mode(scene.toolsettings, [&](Paint &paint) {
        painting |= paint.runtime && paint.runtime->stroke_active;
      });
    }
    if (painting) {
      return true;
    }
  }
  return false;
}

/* Unattended recovery also avoids interrupting input and tools. */
static bool busy(wmWindowManager *wm, const bool explicit_request)
{
  if (unsafe(wm) || (!explicit_request && !quiet(wm)) || wm->runtime->drags.first()) {
    return true;
  }
  for (wmWindow &win : wm->windows) {
    if (bScreen *screen = WM_window_get_active_screen(&win)) {
      for (ScrArea &area : screen->areabase) {
        if (area.spacetype == SPACE_VIEW3D) {
          for (ARegion &region : area.regionbase) {
            if (region.regiontype == RGN_TYPE_WINDOW && region.regiondata &&
                (static_cast<RegionView3D *>(region.regiondata)->rflag & RV3D_NAVIGATING))
            {
              return true;
            }
          }
        }
      }
    }
    if (win.runtime->gesture.first()) {
      return true;
    }
    for (wmEventHandler &base : win.runtime->modalhandlers) {
      if (base.type == WM_HANDLER_TYPE_OP) {
        const wmOperator *op = reinterpret_cast<wmEventHandler_Op *>(&base)->op;
        if (op && !wm_autosave_modal_op_is_passive(op)) {
          return true;
        }
      }
    }
    /* Allow the key or click that invoked explicit autosave. */
    const wmEvent *state = win.runtime->eventstate;
    if (win.active && state && state->val == KM_PRESS &&
        (!explicit_request || ELEM(state->type, MIDDLEMOUSE, RIGHTMOUSE)))
    {
      return true;
    }
    if (!explicit_request && win.active && win.event_queue_check_drag) {
      return true;
    }
    for (const wmEvent &event : win.runtime->event_queue) {
      if (ISMOUSE_GESTURE(event.type) || ISNDOF(event.type) ||
          (!explicit_request &&
           (ISMOUSE(event.type) || ISKEYBOARD(event.type) || IS_EVENT_IME_ANY(event.type))))
      {
        return true;
      }
    }
  }
  return false;
}

static bool outstanding()
{
  for (Job *job : jobs) {
    if (!job->released && (!job->destination.empty() || job->generation == snapshot_generation)) {
      return true;
    }
  }
  return false;
}

/* A timer retry is unattended even when a key or click initiated the request. */
static bool autosave_compatible(wmWindowManager *wm)
{
  return !(U.uiflag & USER_GLOBALUNDO) ||
         (wm->runtime->undo_stack && ED_undosys_autosave_compatible(wm->runtime->undo_stack));
}

static bool autosave_blocked(wmWindowManager *wm)
{
  return save_depth || outstanding() || BLI_time_now_seconds() < waiting_until || busy(wm, false);
}

static int start(Main *bmain,
                 wmWindowManager *wm,
                 const std::string &staging,
                 const std::string &destination,
                 const bool turn,
                 const bool forced = false)
{
  if (save_depth || jobs.size() >= max_jobs || !BLO_snapshot_room() ||
      (turn ? unsafe(wm) :
              (!forced && (outstanding() || BLI_time_now_seconds() < waiting_until ||
                           busy(wm, false)))))
  {
    return 0;
  }
  Mixar_StallScope scope("autosave", "snapshot_capture");
  BlendSaveProfile phases(turn ? "turn" : (destination.empty() ? "point" : "timer"));
  /* Save Copy hooks can edit the authoring state or replace Main. Never
   * retain a pointer into the document across a callback without checking. */
  const uint64_t generation = snapshot_generation;
  const auto same_document = [&]() {
    return bmain == G_MAIN && wm == G_MAIN->wm.first();
  };
  const std::string copy_path = turn ? staging.substr(0, staging.size() - 5) + ".tmp.mixar" : "";
  const auto notify = [&](const eCbEvent event) {
    ++save_depth;
    BLI_SCOPED_DEFER([&]() { --save_depth; });
    BKE_callback_exec_string(bmain, copy_path.c_str(), event);
  };
  bool accepted = false;
  BLI_SCOPED_DEFER([&]() {
    if (turn && !accepted && same_document()) {
      notify(BKE_CB_EVT_SAVE_POST_FAIL);
    }
  });
  if (turn) {
    notify(BKE_CB_EVT_SAVE_PRE);
    if (generation != snapshot_generation || !same_document()) {
      return -1;
    }
    if (unsafe(wm)) {
      return 0;
    }
  }

  ReportList *reports = &wm->runtime->reports;
  std::shared_ptr<BlendSnapshot> captured;
  bool full = false;
  try {
    Payload payload;
    {
      Mixar_StallScope flush_scope("autosave", "snapshot_flush");
      if (turn && (G.fileflags & G_FILE_AUTOPACK)) {
        payload.autopack(*bmain, reports);
      }
      phases.mark("autopack");
      flush_edits(bmain);
      phases.mark("edit_flush");
      if (!turn) {
        payload.recovery(*bmain, reports);
      }
      phases.mark("image_flush");
    }
    const int flags = G.fileflags | G_FILE_RECOVER_WRITE | G_FILE_COMPRESS;
    const AgentBubbleWriteStash stash = wm_agent_bubble_windows_unlink_for_write(bmain, wm);
    BLI_SCOPED_DEFER([&]() { wm_agent_bubble_windows_relink_after_write(bmain, wm, stash); });
    phases.mark("screens_unlink");
    Mixar_StallScope serialize_scope("autosave", "snapshot_serialize");
    const char *path = destination.empty() ? staging.c_str() : destination.c_str();
    captured = BLO_snapshot_capture(bmain, path, flags, reports, full, !destination.empty());
    phases.mark("file");
  }
  catch (const std::exception &) {
    captured.reset();
  }
  phases.mark("screens_relink");
  if (!captured) {
    return full ? 0 : -1;
  }
  try {
    auto job = std::make_unique<Job>();
    do {
      next_ticket = next_ticket == INT_MAX ? 1 : next_ticket + 1;
    } while (std::any_of(jobs.begin(), jobs.end(), [](const Job *other) {
      return other->ticket == next_ticket;
    }));
    job->ticket = next_ticket;
    job->generation = snapshot_generation;
    job->staging = staging;
    job->destination = destination;
    jobs.reserve(max_jobs);
    job->thread = std::thread([task = job.get(), stream = std::move(captured)]() mutable {
      /* No context, Main, ID, window, RNA, reports or Python on this thread. */
      bool ok = false;
      try {
        ok = BLO_snapshot_write(*stream, task->staging.c_str(), task->cancel, task->waiting);
      }
      catch (const std::exception &) {
        /* Report failure through the main-thread consumer. */
      }
      stream.reset();
      task->result.store(ok ? 1 : -1);
    });
    Job *task = job.release();
    jobs.push_back(task);
    BLI_timer_register(uintptr_t(task), finish, task, release, 0.1, true);
    if (turn) {
      /* The logical copy path identifies this capture. Only publication
       * yields a readable file. No temporary Main state survives into post. */
      accepted = true;
      notify(BKE_CB_EVT_SAVE_POST);
      if (generation != snapshot_generation || !same_document() || unsafe(wm)) {
        cancel_job(*task);
        return -1;
      }
    }
    else {
      quiet_deadline = -1;
    }
    return task->ticket;
  }
  catch (const std::exception &) {
    return -1;
  }
}

static int native_start(Main *bmain, wmWindowManager *wm, const char *path)
{
  char uuid[37];
  BLI_uuid_format(uuid, BLI_uuid_generate_random());
  const std::string staging = fmt::format("{}.{}.part", path, uuid);
  if (staging.size() >= FILE_MAX) {
    return -1;
  }
  return start(bmain, wm, staging, path, false, true);
}

}  // namespace snapshot

/* The optimistic Send bubble is transient. Keep it out of periodic files.
 * Expire defensively if a script reload removes the cancellation callback. */
void WM_snapshot_waiting(wmWindowManager * /*wm*/, const bool waiting)
{
  if (BLI_thread_is_main()) {
    snapshot::waiting_until = waiting ? BLI_time_now_seconds() + 3.0 : 0;
  }
}

bool WM_snapshot_ready(wmWindowManager *wm)
{
  return BLI_thread_is_main() && wm && snapshot::jobs.size() < snapshot::max_jobs &&
         BLO_snapshot_room() && !snapshot::unsafe(wm);
}

int WM_snapshot_start(wmWindowManager *wm, bContext *C, const char *staging, const bool turn)
{
  if (!BLI_thread_is_main() || !wm || wm != CTX_wm_manager(C) || CTX_data_main(C) != G_MAIN ||
      !staging || strlen(staging) >= FILE_MAX || !BLI_path_is_abs_from_cwd(staging) ||
      BLI_path_is_rel(staging) || !StringRef(staging).endswith(".part"))
  {
    return -1;
  }
  return snapshot::start(G_MAIN, wm, staging, "", turn);
}

int WM_snapshot_poll(wmWindowManager * /*wm*/, const int ticket, const bool wait)
{
  if (BLI_thread_is_main()) {
    for (snapshot::Job *job : snapshot::jobs) {
      if (job->ticket == ticket && job->destination.empty() && !job->released) {
        if (job->claimed) {
          /* A live Python publisher renews while hashing or syncing. An
           * abandoned publisher after script reload still times out. */
          job->ready_at = BLI_time_now_seconds();
          return -1;
        }
        if (wait && job->thread.joinable()) {
          job->waiting.store(true);
          job->thread.join();
        }
        const int result = job->result.load();
        job->claimed = result != 0;
        job->ready_at = 0;
        return result;
      }
    }
  }
  return -1;
}

void WM_snapshot_finish(wmWindowManager *wm, const int ticket, const bool filed)
{
  if (!BLI_thread_is_main()) {
    return;
  }
  for (snapshot::Job *job : snapshot::jobs) {
    if (job->ticket == ticket && job->destination.empty() && !job->released) {
      if (!job->claimed) {
        /* A stale point or refused Send abandons the unclaimed file. */
        snapshot::cancel_job(*job);
        return;
      }
      job->released = true;
      if (filed && wm && wm == G_MAIN->wm.first() && job->generation == snapshot_generation) {
        wm->autosave_scheduled = false;
        wm_autosave_timer_begin(wm);
      }
      return;
    }
  }
}
