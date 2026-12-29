#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in a disposable signed-out GUI QA session. Keep input and other jobs idle.

QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT follow idle_performance_e2e.
Use an empty document, dismissed onboarding and normal WM sleep. The second
sample includes profiler overhead. Compare CPU using the first sample only.
"""
import inspect
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


def measure(seconds):
    import bpy
    import sys
    import time

    assert not bpy.app.use_event_simulate and sys.getprofile() is None
    wm = bpy.context.window_manager
    assert not wm.mixie_chat_is_logged_in or wm.mixie_chat_is_guest
    scene = bpy.context.scene
    assert not scene.mixie_chat_is_busy
    # The QA server drives this generator. No extra repeating sampler.
    start = time.perf_counter()
    cpu = time.process_time()
    yield seconds
    core = 100 * (time.process_time() - cpu) / (time.perf_counter() - start)
    active = None
    stats = {}
    thread_clock = getattr(time, 'thread_time', time.process_time)
    modal = [op.bl_idname for win in wm.windows for op in win.modal_operators]
    dirty = bpy.data.is_dirty

    def profile(frame, event, _arg):
        nonlocal active
        if active is None:
            if event != 'call':
                return
            module = frame.f_globals.get('__name__') or ''
            if not module.startswith(('mixar.', 'startup.bootstrap')):
                return
            code = frame.f_code
            key = f'{module}.{code.co_qualname}:{code.co_firstlineno}'
            active = (frame, key, time.perf_counter(), thread_clock())
        elif event == 'return' and frame is active[0]:
            _, key, wall, cpu = active
            active = None
            elapsed = 1000 * (time.perf_counter() - wall)
            cost = 1000 * (thread_clock() - cpu)
            row = stats.setdefault(key, [0, 0, 0, 0])
            row[0] += 1
            row[1] += cost
            row[2] += elapsed
            row[3] = max(row[3], elapsed)

    start = time.perf_counter()
    sys.setprofile(profile)
    try:
        yield seconds
    finally:
        sys.setprofile(None)
        active = None
    elapsed = time.perf_counter() - start
    rows = [dict(callback=key, count=n, hz=n/elapsed, thread_ms=cpu,
                 mean_ms=wall/n, max_ms=peak) for key, (n, cpu, wall, peak) in stats.items()]
    return dict(unprofiled_one_core_percent=core, elapsed=elapsed, modals=modal,
                dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                callbacks=sorted(rows, key=lambda r: -r['thread_ms']))


def run(qa):
    qa.dismiss_splash()
    out = Path(os.environ['QA_SCENARIO_OUT'])
    out.mkdir(parents=True, exist_ok=True)
    qa.snap(str(out / "idle.png"))
    qa.eval('bpy.app.use_event_simulate=False\nresult=True')
    seconds = float(os.getenv('QA_IDLE_SECONDS', '10'))
    return qa.step('signed-out-census', qa.eval,
                   inspect.getsource(measure) + f'\nresult=measure({seconds!r})')


if __name__ == "__main__":
    run_scenario("idle_python_census", run)
