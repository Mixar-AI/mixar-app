/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "bpy_task_mesh_transfer.hh"
#include <memory>
#include <string>
#include <vector>

/** Additional declared root, borrowed until Main preparation retains it.
 * Uses the script's epoch, context and native checkpoint policy. */
struct BPYTaskScriptRoot {
  PyObject *mesh = nullptr;
  PyObject *collection = nullptr;
  PyObject *object = nullptr;
  blender::mixar::parallel::NativeHandle handle;
};

/** Internal trusted source record, NOT a user-facing admission mechanism.
 * Caller validates roots and excludes unclassified native actors for the whole
 * batch. Python inputs are borrowed here; preparation retains them before any
 * workers launch. Each task receives separate globals and builtins
 * dictionaries.
 */
struct BPYTaskScript {
  std::string source;
  std::string filename;
  PyObject *bindings = nullptr;
  PyObject *mesh = nullptr;
  PyObject *collection = nullptr;
  blender::mixar::parallel::NativeHandle handle;
  uint64_t epoch = 0;
  BPYTaskNativeCheckpoint checkpoint = {};
  // Optional context inputs. Main creates a fresh manager for every script.
  PyObject *scene = nullptr;
  PyObject *active_object = nullptr;
  PyObject *selection = nullptr;
  std::vector<BPYTaskScriptRoot> additional_roots;
  bool allow_creation = false; // Audited Main registration and worker adoption.
  PyObject *builtins =
      nullptr; // Optional exact dict, copied per task during Main preflight.
};

struct BPYTaskScriptPolicy {
  std::atomic<bool> *cancelled = nullptr;
  std::chrono::steady_clock::time_point deadline;
  void (*on_failure)(void *) = nullptr; // Native-only; must not throw.
  void *failure_data = nullptr;
  bool record_undo = false; // Main memfile checkpoints; final undo reaches the
                            // latest checkpoint.
  // Trusted diagnostic fault injection only. Called on detached Main before
  // each std::thread construction; may throw, must not call Python or hold
  // pins. Active includes the reserved slot for this attempted launch.
  void (*launch_checkpoint)(size_t, const std::atomic<int> &, void *) = nullptr;
  void *launch_checkpoint_data = nullptr;
};

/** Internal Main-owned asynchronous lifetime, not GUI admission. The caller
 * excludes unclassified native/Main actors until finish. All methods except
 * ready require attached Main without pins. start retains the needed Python
 * inputs before returning; source records may then be destroyed. Native policy
 * callback/checkpoint data and an external cancellation flag remain borrowed
 * and must outlive finish. poll executes at most one synchronous Main action;
 * it does not wait for native drains or worker completion. finish rejects live
 * workers, then publishes/records undo exactly once and caches its outcome.
 * Destroy only after finish in normal use. Early destruction is an emergency
 * blocking cancel/drain/finalize fallback, never detached worker abandonment.
 */
class BPYTaskScriptSession {
  struct State;
  std::unique_ptr<State> state_;
  explicit BPYTaskScriptSession(std::unique_ptr<State> state);

public:
  ~BPYTaskScriptSession();
  BPYTaskScriptSession(const BPYTaskScriptSession &) = delete;
  BPYTaskScriptSession &operator=(const BPYTaskScriptSession &) = delete;
  static std::unique_ptr<BPYTaskScriptSession>
  start(const std::vector<BPYTaskScript> &scripts,
        const BPYTaskScriptPolicy &policy);
  bool ready() const;
  bool finished() const; // Main-only finalized-state metadata.
  bool poll(); // True when all workers have returned; false can also set PyErr.
  /** Tag new worker changes inside a granted, exclusively drained Main frame.
   */
  bool publish_frame();
  void cancel();
  void wait(); // Blocking background adapter, not an interactive scheduler.
  PyObject *
  finish(); // New reference; repeated finish returns the same outcome.
};

/** Main thread, attached, no lifetime pins. Compiles all sources before
 * launching. Returns {tasks, worker_wall_seconds, main_dispatch_executed}; each
 * task owns result/error/stdout/filename/thread attribution. Runtime exceptions
 * stay per task. Preflight failures raise before launch. Thread launch failures
 * join every started worker and return launch_error plus explicit not_started
 * rows, preserving completed/partial edits for controller persistence.
 * Result is the script's __result__ binding, default None. No forced
 * interruption or rollback; cancellation/deadlines apply during cooperative
 * Python tracing and at admitted API boundaries. Blocking native calls and
 * trace tampering are not governed by a hard timeout. */
PyObject *BPY_task_scripts_run(const std::vector<BPYTaskScript> &scripts,
                               const BPYTaskScriptPolicy &policy);
