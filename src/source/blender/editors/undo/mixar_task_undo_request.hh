/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
struct bContext;
enum class MixarUndoRequest { Inactive, Deferred, Rejected };
/** Only directional global undo. Values are copied, no borrowed UI pointers.
 * Inactive preserves the synchronous caller; Deferred means queued intent,
 * never an already-applied undo. Caller must stop either way on Rejected. */
MixarUndoRequest ED_mixar_task_undo_request(bContext *C, bool redo,
                                            bool refresh);
/** Native synchronous direction entry: permit one call from the owned replay,
 * reject nested calls from its callbacks and unsafe active-script transitions.
 */
bool ED_mixar_task_undo_direction_allowed();
