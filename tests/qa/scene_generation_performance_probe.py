# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary probes, loaded with QA eval into an isolated GUI process.

Records main-loop gaps and phase timings without changing execution policy.
Set MIXAR_QA_OUT at launch. Restart the QA app to remove all instrumentation.
"""
import functools
import faulthandler
import json
import os
import time
from pathlib import Path

import bpy

from mixar.modules.common.agent_execution import scene_cost
from mixar.modules.operation_history.core import capture_service
from mixar.modules.space_mixie_chat.core import executor as scripts
from mixar.modules.space_mixie_chat.core import main_thread_executor as mt
from mixar.modules.space_mixie_chat.core.executor import ScriptExecutor

ROOT = Path(os.environ['MIXAR_QA_OUT'])
TIMINGS = open(ROOT / 'scene-performance.jsonl', 'a', buffering=1)
STACKS = open(ROOT / 'scene-performance-stacks.txt', 'a', buffering=1)
SEQ = 0
LAST_TICK = time.monotonic()
LAST_LOG = 0
PHASE_STACK = []
EXCLUSIVE = None


def record(kind, **data):
    TIMINGS.write(json.dumps(dict(kind=kind, wall=time.time(), **data)) + '\n')


def wrap(owner, name):
    original = getattr(owner, name)

    @functools.wraps(original)
    def timed(*args, **kwargs):
        sample = EXCLUSIVE
        start = time.monotonic()
        PHASE_STACK.append(0.0)
        try:
            return original(*args, **kwargs)
        finally:
            seconds = time.monotonic() - start
            own = seconds - PHASE_STACK.pop()
            if PHASE_STACK:
                PHASE_STACK[-1] += seconds
            if sample is None:
                record('phase', phase=name, seconds=seconds)
            else:
                # No file writes inside the timed script. Both scene captures
                # accumulate under one label, excluding nested phase time.
                sample[name] = sample.get(name, 0.0) + own

    setattr(owner, name, timed)


# Snapshot and diff timings are nested inside script_snapshot and script_changes.
# Keep the old labels for back-to-back runs with a pre-native Python overlay.
for phase in ('parse_checked', 'script_snapshot', 'script_changes', 'snapshot_mesh_sizes',
              'exec_with_time_limit', 'repair_changed_meshes', 'restore_original_materials',
              'refresh_edit_meshes', 'snapshot_collection_iterations', 'guard_mesh_conversions',
              'make_sandboxed_bpy', 'get_safe_builtins'):
    if hasattr(scripts, phase):
        wrap(scripts, phase)
wrap(scene_cost, 'scene_geometry_cost')
for phase in ('_prime_scene_baseline', '_capture_scene'):
    wrap(capture_service, phase)
for phase in ('route_request', 'restore_after', 'archive_history'):
    wrap(mt, phase)
for phase in ('_capture_scene_state', '_push_undo_checkpoint', '_detect_changes',
              '_snapshot_handlers', '_cleanup_handlers'):
    wrap(ScriptExecutor, phase)

original_execute = ScriptExecutor.execute


@functools.wraps(original_execute)
def execute(self, script, *args, **kwargs):
    global SEQ, EXCLUSIVE
    SEQ += 1
    seq = SEQ
    (ROOT / f'performance-script-{seq:04}.py').write_text(script)
    record('script_start', seq=seq, info=mt.get_inflight_script(),
           objects=len(bpy.data.objects))
    previous = EXCLUSIVE
    EXCLUSIVE = {}
    start = time.monotonic()
    try:
        return original_execute(self, script, *args, **kwargs)
    finally:
        elapsed = time.monotonic() - start
        sample, EXCLUSIVE = EXCLUSIVE, previous
        sample["other"] = elapsed - sum(sample.values())
        for key, value in sample.items():
            record('phase', seq=seq, phase=key, seconds=value, exclusive=True)
        record('script_end', seq=seq, seconds=elapsed,
               non_undo_ms=1000 * (elapsed - sample.get('_push_undo_checkpoint', 0.0)),
               exclusive_ms={key: round(1000 * value, 3) for key, value in sample.items()},
               objects=len(bpy.data.objects))


ScriptExecutor.execute = execute


def heartbeat():
    global LAST_TICK, LAST_LOG
    now = time.monotonic()
    gap = now - LAST_TICK
    LAST_TICK = now
    if gap > .5 or now - LAST_LOG > 5:
        record('heartbeat', gap=gap, objects=len(bpy.data.objects),
               inflight=mt.get_inflight_script())
        LAST_LOG = now
    faulthandler.cancel_dump_traceback_later()
    faulthandler.dump_traceback_later(3, repeat=True, file=STACKS)
    return .1


bpy.app.timers.register(heartbeat, first_interval=.1, persistent=True)
record('instrumentation_ready', pid=os.getpid())
