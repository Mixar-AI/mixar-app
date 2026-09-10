/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "bpy_task_changes.hh"
#include "bpy_task_creation.hh"
#include "bpy_task_output.hh"
#include "bpy_task_roots.hh"
#include "bpy_task_script.hh"
#include <exception>
#include <thread>

struct BPYTaskPreparedScript {
  PyObject *code = nullptr, *globals = nullptr;
  PyObject *result = nullptr, *error = nullptr;
  PyObject *affected = nullptr, *publication_error = nullptr;
  blender::mixar::parallel::TaskChangeJournal changes;
  PyObject *context = nullptr, *matrix_token = nullptr;
  BPYTaskRootSet roots;
  std::unique_ptr<BPYTaskCreation> creation;
  std::shared_ptr<BPYTaskOutput> output = std::make_shared<BPYTaskOutput>();
  std::thread::id thread;
  uint64_t frame_publication_revision = 0; // Main-only acknowledgment.
  uint64_t conflicts = 0;
  uint64_t execution_events = 0;
  bool launched = false, execution_started = false;
  std::string filename;
  uint64_t epoch = 0;
  BPYTaskNativeCheckpoint checkpoint = {};
  ~BPYTaskPreparedScript();
};
PyObject *BPY_task_scripts_collect(
    const std::vector<std::unique_ptr<BPYTaskPreparedScript>> &tasks,
    double wall, uint64_t main_calls, bool undo_recorded, PyObject *undo_error,
    PyObject *launch_error);
PyObject *BPY_task_launch_exception(std::exception_ptr exception);
