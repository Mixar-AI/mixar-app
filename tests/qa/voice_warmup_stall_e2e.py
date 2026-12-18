# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay a delayed credential lookup without touching credentials or audio."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

START = """
import builtins, os, time, threading
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from mixar.bootstrap import voice_input
assert os.environ.get('MIXAR_QA') == '1'
stats = drv.voice_stats = dict(worker=[], calls=[], closed=False, prepared=False, generation=0)
def slow(state=stats, clock=time, threads=threading, main=threading.get_ident()):
    state['worker'].append(threads.get_ident() != main)
    clock.sleep(.4)
    return 'old-account'
def prepare(*args, state=stats):
    state['prepared'] = True
def close(state=stats):
    state['closed'] = True
# Only the isolated bootstrap's imports see these substitutes.
fake = {
    'mixar.modules.auth.core.auth': SimpleNamespace(
        get_access_token=slow,
        try_credential_generation=lambda s=stats, ctx=nullcontext: ctx(s['generation'])),
    'mixar.modules.space_mixie_chat.core': SimpleNamespace(
        voice=SimpleNamespace(available=lambda: True, is_listening=lambda: False)),
    'mixar.modules.space_mixie_chat.core.voice_input': SimpleNamespace(
        warmup=SimpleNamespace(shutdown=close, prepare=prepare)),
}
def local_import(name, *args, modules=fake, real=builtins.__import__, **kwargs):
    return modules[name] if name in modules else real(name, *args, **kwargs)
ns = drv.voice_ns = {'__builtins__': dict(vars(builtins), __import__=local_import)}
path = Path(voice_input.__file__)
exec(compile(path.read_text(), str(path), 'exec'), ns)
ns['_permission_status'] = 0
def tick(state=stats, prepare=ns['_prepare'], clock=time.perf_counter):
    start = clock()
    delay = prepare()
    if not state['calls']:
        state['generation'] += 1  # Simulate logout between submission and the next poll.
    state['calls'].append(round((clock()-start)*1000, 1))
    return delay if delay and delay < 5 and len(state['calls']) < 25 else None
drv.voice_tick = tick
bpy.app.timers.register(tick)
result = True
"""
STOP = """
if bpy.app.timers.is_registered(drv.voice_tick):
    bpy.app.timers.unregister(drv.voice_tick)
drv.voice_ns['unregister']()
result = True
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.step("Schedule delayed sign-out lookup", qa.eval, START)
    try:
        qa.wait("drv.voice_stats['closed'] or drv.voice_stats['prepared']", timeout=8)
        stats = qa.eval("result = drv.voice_stats")
    finally:
        qa.eval(STOP)
    qa.cmd("snap", path=str(out / "viewport.png"), area="VIEW_3D")
    assert stats["closed"] and not stats["prepared"], stats
    assert stats["worker"] == [True] and max(stats["calls"]) < 250, stats
    return stats


if __name__ == "__main__":
    run_scenario("voice_warmup_stall_e2e", run)
