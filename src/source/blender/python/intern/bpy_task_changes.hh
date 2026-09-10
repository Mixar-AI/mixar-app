/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_mixar_task_changes.hh"
#include "bpy_task_roots.hh"
struct BPYTaskCreation;
/** Main after every worker joined. Tags all resolvable journal entries before
 * allocating a result tuple. Returns attributed ID/flag dictionaries. Error
 * means publication is incomplete; it must not become a successful task. */
PyObject *
BPY_task_changes_publish(blender::mixar::parallel::TaskChangeJournal &journal,
                         const BPYTaskRootSet &roots,
                         const BPYTaskCreation *creation);

/** Main inside an exclusively drained frame. Tag entries newer than cursor;
 * advance only after success. Final cumulative attribution is not consumed. */
bool BPY_task_changes_publish_frame(
    blender::mixar::parallel::TaskChangeJournal &journal,
    const BPYTaskRootSet &roots, const BPYTaskCreation *creation,
    uint64_t &cursor);
