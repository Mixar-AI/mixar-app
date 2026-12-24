# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Redraw and screenshot the window while a long Cycles render runs.

Run against a disposable QA app, large_scene_chat_e2e.py builds the scene. The
stall log is read from disk, so a window that never answers still names the
call holding it. RENDER_REDRAW_OBJECTS picks the scene size.
"""
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import QA  # noqa: E402
from large_scene_chat_e2e import BUILD, RENDER  # noqa: E402

OBJECTS = int(os.environ.get("RENDER_REDRAW_OBJECTS", "30000"))
PLACE = """
import os
from mixar.modules.common.utils import stall_log
result = [stall_log.stall_log_path(), os.getpid(), bpy.context.preferences.system.gpu_backend]
"""


def rows(path, pid):
    found = []
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("pid", pid) == pid:
                found.append(row)
    except OSError as error:
        print("no stall log:", error)
    return found


def main():
    out = Path(os.environ["QA_SCENARIO_OUT"])
    qa, failed = QA(), []
    path, pid, backend = qa.eval(PLACE)
    print("backend", backend, "objects", qa.eval(BUILD.replace("COUNT", str(OBJECTS))), flush=True)
    time.sleep(5)

    def timed(label, call, limit):
        start = time.monotonic()
        try:
            call()
        except Exception as error:  # noqa: BLE001
            failed.append(label)
            print(f"FAIL {label} {time.monotonic() - start:.1f}s {type(error).__name__} {error}"[:240], flush=True)
            return False
        took = time.monotonic() - start
        slow = took > limit
        if slow:
            failed.append(label)
        print(f"{'FAIL' if slow else 'PASS'} {label} {took:.2f}s", flush=True)
        return True

    def redraw(kind):
        code = ("window = drv.main_window()\n"
                "with bpy.context.temp_override(window=window, screen=window.screen):\n"
                f"    bpy.ops.wm.redraw_timer(type='{kind}', iterations=1)\nresult = True")
        return lambda: qa.cmd("eval", code=code, _sock_timeout=30)

    def snap(name):
        return lambda: qa.cmd("snap", path=str(out / name), _sock_timeout=40)

    timed("screenshot before render", snap("before.png"), 10)
    qa.eval(RENDER)
    time.sleep(4)
    print("rendering", qa.eval("result = bpy.app.is_job_running('RENDER')"), flush=True)
    for label, call in (("draw", redraw("DRAW")), ("draw and swap", redraw("DRAW_WIN_SWAP")),
                        ("screenshot during render", snap("during.png"))):
        if not timed(label, call, 5):
            time.sleep(12)  # the freeze watcher writes while the loop is still stuck
            break
    log = rows(path, pid)
    special = [r for r in log if r.get("kind")]
    worst = sorted((r for r in log if "ms" in r), key=lambda r: -r["ms"])[:4]
    for row in worst + special[-6:]:
        print(json.dumps(row)[:1500], flush=True)
    print("FAIL " + ", ".join(failed) if failed else "PASS")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
