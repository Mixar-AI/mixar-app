# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fresh isolated Dev profile only. Exercise real saves with an artificially slow unlink."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


PREPARE = """
import os, time, threading
from mixar.modules.session_recovery import journal, runtime as rt
jr = rt._state['journal']
assert os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath and jr.seq == 0
assert not rt._busy()
def seed(rt=rt, jr=jr):
    if jr.seq < 3:
        if not rt.snapshots._queue:
            rt.write_save_point(['timer'])
        return .2
bpy.app.timers.register(seed)
result = True
"""
INSTALL = """
import time, threading
from mixar.modules.session_recovery import journal, runtime as rt
jr = rt._state['journal']
drv.rec_old = jr.data['save_points'][0]['file']
drv.rec_remove = journal._remove
drv.rec_checks = []
drv.rec_ticks = []
def delayed(path, old=drv.rec_old, remove=drv.rec_remove, checks=drv.rec_checks,
            clock=time, threads=threading, main=threading.get_ident()):
    if path == old:
        checks.append(threads.get_ident() != main)
        clock.sleep(.4)
    remove(path)
def heartbeat(ticks=drv.rec_ticks, clock=time.monotonic, end=time.monotonic()+5):
    ticks.append(clock())
    return .01 if clock() < end else None
drv.rec_beat = heartbeat
bpy.app.timers.register(heartbeat)
journal._remove = delayed
result = True
"""
ROTATE = """
import time
from mixar.modules.session_recovery import runtime as rt
scheduler = rt._state['scheduler']
scheduler.last_save_at = rt._mono() - 180
scheduler.note_change()
start = time.perf_counter()
rt._tick()
result = round((time.perf_counter()-start)*1000, 1)
"""
CHECK = """
import os
from mixar.modules.session_recovery import runtime as rt, journal
jr = rt._state['journal']
points = journal.read_manifest(jr.dir)['save_points']
assert points == jr.data['save_points']
assert all(os.path.getsize(p['file']) > 0 for p in points)
assert not bpy.data.filepath
ticks = drv.rec_ticks
result = dict(seq=[p['seq'] for p in points], worker=drv.rec_checks,
              max_gap_ms=round(max(b-a for a,b in zip(ticks,ticks[1:]))*1000, 1))
"""
RESTORE = """
from mixar.modules.session_recovery import journal
journal._remove = drv.rec_remove
if bpy.app.timers.is_registered(drv.rec_beat):
    bpy.app.timers.unregister(drv.rec_beat)
result = True
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.step("Write three native recovery files", qa.eval, PREPARE)
    qa.wait("len(__import__('mixar.modules.session_recovery.runtime', fromlist=['_state'])._state['journal'].data['save_points']) == 3", timeout=20)
    qa.eval(INSTALL)
    try:
        qa.wait("len(drv.rec_ticks) >= 5", timeout=3)
        elapsed = qa.step("Trigger recovery timer", qa.eval, ROTATE)
        qa.wait("not __import__('os').path.exists(drv.rec_old)", timeout=8)
        qa.wait("len(drv.rec_ticks) >= 10", timeout=3)
        stats = qa.eval(CHECK)
    finally:
        qa.eval(RESTORE)
    stats["tick_ms"] = elapsed
    qa.cmd("snap", path=str(out / "viewport.png"), area="VIEW_3D")
    assert stats["seq"] == [2, 3, 4], stats
    assert stats["worker"] == [True] and stats["max_gap_ms"] < 300, stats
    return stats


if __name__ == "__main__":
    run_scenario("recovery_cleanup_e2e", run)
