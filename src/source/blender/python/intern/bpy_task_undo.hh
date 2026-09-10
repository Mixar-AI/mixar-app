/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
#include <cstdint>

struct bContext;
struct UndoStack;
struct UndoStep;

/** Main-owned snapshots around an admitted batch. No snapshot runs on workers.
 * Runtime failures retain their edits in the final snapshot. Undo is explicit,
 * after join. Granted Main checkpoints capture the shared scene
 * chronologically; finalization records changes since the latest checkpoint,
 * not per-script rollback.
 */
class BPYTaskUndo {
  bool enabled_, recorded_ = false;
  bContext *context_ = nullptr;
  UndoStack *stack_ = nullptr;
  uint64_t epoch_ = 0;
  unsigned manager_uid_ = 0;

public:
  explicit BPYTaskUndo(bool enabled) : enabled_(enabled) {}
  bool begin();
  /** New reference to None or the attributed checkpoint exception. */
  PyObject *finish();
  bool recorded() const { return recorded_; }
};
