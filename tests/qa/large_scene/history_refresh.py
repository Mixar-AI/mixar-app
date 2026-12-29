# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify the deferred history baseline outside the timed viewport walk."""
import sys
import time
from types import SimpleNamespace


def refresh(trigger):
    import bpy
    from mixar.modules.operation_history.core import capture_service as capture
    from mixar.modules.operation_history.ui.operators.restore import before_edit

    scene = bpy.context.scene
    uid = scene.session_uid
    previous = capture._prev.get(uid)
    assert capture._awaiting_restore(scene)
    assert bpy.app.timers.is_registered(capture._restore_tick)
    print("HISTORY_BEGIN", trigger, file=sys.stderr, flush=True)
    if trigger == "quiet":
        # A synchronous background script owns the event loop until it returns.
        remaining = capture._restore_deadline - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        assert capture._restore_tick() is None
    else:
        assert trigger == "edit"
        before_edit(SimpleNamespace(type="G", value="PRESS"))
    assert not capture.restore_pending()
    baseline = capture._prev[uid]
    assert baseline is not previous
    obj = bpy.context.view_layer.objects.active
    row = baseline.snapshot("row", 0, baseline.token, obj.name)
    assert row[0] == obj.session_uid and tuple(row[3]) == tuple(obj.location)
    assert capture._restore_tick() is None and capture._prev[uid] is baseline
    print("HISTORY_END", trigger, file=sys.stderr, flush=True)


def check(log):
    marker = "UNDO_HISTORY_SNAPSHOT result="
    assert marker + "mismatch" not in log
    _, start, rest = log.partition("GRAPH_BEGIN undo ")
    assert start
    for trigger in ("quiet", "edit"):
        before, start, rest = rest.partition("HISTORY_BEGIN " + trigger + "\n")
        assert start and marker not in before, (trigger, before[-500:])
        section, end, rest = rest.partition("HISTORY_END " + trigger + "\n")
        assert end and section.count(marker) == 1 and marker + "ok" in section, section
