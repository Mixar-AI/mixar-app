# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Opt-in Python post-handler attribution for a disposable undo replay or uw.py."""

import sys
from time import perf_counter_ns


def install(bpy):
    handlers = bpy.app.handlers
    starts = {}
    targets = {}
    old = sys.getprofile()

    def refresh(*_args):
        targets.clear()
        for event in ("undo_post", "redo_post"):
            for fn in getattr(handlers, event):
                code = getattr(fn, "__code__", None)
                if code:
                    targets[code] = f"{event} {fn.__module__}.{fn.__qualname__}"

    def profile(frame, event, arg):
        if old:
            old(frame, event, arg)
        if event == "call" and frame.f_code in targets:
            starts[frame] = perf_counter_ns()
        elif event == "return" and frame in starts:
            elapsed = (perf_counter_ns() - starts.pop(frame)) / 1e6
            print(f"UNDO_CALLBACK {targets.get(frame.f_code)} ms={elapsed:.3f}",
                  file=sys.stderr, flush=True)

    refresh()
    # Observe actual dispatch, including handlers registered after a reload.
    # Profiling Python perturbs timings. Use a separate pass for the wall clock.
    for event in ("undo_pre", "redo_pre"):
        getattr(handlers, event).append(handlers.persistent(refresh))
    sys.setprofile(profile)


if __name__ == "__main__":
    import bpy
    install(bpy)
