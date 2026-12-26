# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One disposable windowed server per undo reader replay."""
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

from qa_child import owned
from windows_qa import HERE, binary, evidence, harness, measure, verdict

VERIFY = dict(MIXAR_PER_TAB_UNDO="1", MIXAR_UNDO_SERIAL="0", MIXAR_UNDO_VERIFY="1",
              MIXAR_UNDO_PROFILE="1", MIXAR_UNDO_VERIFY_USERS="1",
              MIXAR_UNDO_TRACE_IDS="1", MIXAR_UNDO_REFERENCE="0")


def validate(log):
    users = encodes = links = done = 0
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            for value in re.findall(r"UNDO_USERS errors=(\S+)", line):
                if value != "0":
                    raise RuntimeError(f"UNDO_USERS errors={value}")
                users += 1
            for value in re.findall(r"MIXAR_UNDO_ENCODE result=(\S+)", line):
                if value != "ok":
                    raise RuntimeError(f"MIXAR_UNDO_ENCODE result={value}")
                encodes += 1
            for value in re.findall(r"UNDO_LINKS result=(\S+)", line):
                if value != "ok":
                    raise RuntimeError(line.strip())
                links += 1
            done += line.startswith("QA_UNDO_COMPLETE")
    if not (users and encodes and links and done):
        raise RuntimeError(f"Incomplete native output (UNDO_USERS={users}, encodes={encodes}, links={links}, done={done})")


def wait_server(proc, port):
    qa = harness(port)
    end = time.monotonic() + 90
    while proc.poll() is None and time.monotonic() < end:
        try:
            pid = qa.cmd("eval", code="import os; result = os.getpid()", _sock_timeout=10)
        except (ConnectionRefusedError, TimeoutError):
            time.sleep(.25)
            continue
        if pid != proc.pid:
            raise RuntimeError("Refusing to drive an unrelated server")
        return qa
    raise RuntimeError(f"Private QA server did not start, exit={proc.poll()}")


def schedule(folder):
    # A full differential can exceed the server's single-RPC limit. Let the
    # process lifetime bound the replay and leave the QA pump free to return.
    script = str(HERE / "undo_coverage_e2e.py")
    argv = [script, "--", "--" + folder.name, "--objects", "512", "--seed", "9051",
            "--out", str(folder)]
    return f"""
import runpy, sys, traceback
def replay():
    old = sys.argv
    try:
        sys.argv = {argv!r}
        if not __debug__ or not bpy.context.window_manager.mixar_per_tab_undo:
            raise RuntimeError("Undo assertions or per-tab undo disabled")
        runpy.run_path({script!r}, run_name="__main__")
        print("QA_UNDO_COMPLETE", flush=True)
    except BaseException:
        traceback.print_exc()
    finally:
        sys.argv = old
        bpy.context.preferences.view.use_save_prompt = False
        bpy.app.use_userpref_skip_save_on_exit = True
        with bpy.context.temp_override(window=drv.main_window()):
            bpy.ops.wm.quit_blender()
bpy.app.timers.register(replay, first_interval=.25, persistent=True)
result = True
"""


def main():
    exe, root = binary(), evidence("undo")
    server = Path(os.environ["QA_HARNESS"]).resolve() / "driver" / "qa_server.py"

    def replay(folder, env, log):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env.update(VERIFY, MIXAR_QA_PORT=str(port))
        command = [exe, "--factory-startup", "--offline-mode", "--disable-autoexec",
                   "--python-use-system-env", "--enable-event-simulate",
                   "--python-exit-code", "1", "--python", str(server)]
        with log.open("wb") as output:
            with owned(command, env=env, stdout=output, stderr=subprocess.STDOUT) as proc:
                qa = wait_server(proc, port)
                qa.cmd("eval", code=schedule(folder), _sock_timeout=30)
                status = proc.wait(timeout=1200)
        if status:
            raise RuntimeError(f"Private app exited {status}")
        validate(log)
        for report in ("coverage", folder.name):
            if not (folder / (report + ".json")).stat().st_size:
                raise RuntimeError(f"Empty {report} report")

    return verdict([measure(root, mode, replay) for mode in ("review", "inventory", "sequences")])


if __name__ == "__main__":
    sys.exit(main())
