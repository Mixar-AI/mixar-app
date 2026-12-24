# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Common setup and short stdout verdicts for the Windows scenario runner."""
from collections import deque
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

HERE = Path(__file__).resolve().parent


def harness(port=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    scenarios = str(Path(os.environ["QA_HARNESS"]) / "scenarios")
    if scenarios not in sys.path:
        sys.path.insert(0, scenarios)
    from lib import QA
    return QA(port=port if port is not None else int(os.environ["MIXAR_QA_PORT"]))


def binary():
    path = Path(harness().eval("result = bpy.app.binary_path"))
    # The WIN32 launcher creates a new console and may exit immediately.
    # The sibling console target accepts ordinary inherited stdout/stderr.
    if path.name.lower() == "mixar-launcher.exe":
        path = path.with_name("mixar.exe")
    if not path.is_absolute() or not path.is_file():
        raise RuntimeError(f"Missing app executable {path}")
    return str(path)


def evidence(prefix):
    out = Path(os.environ["QA_SCENARIO_OUT"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=prefix + "-", dir=out))
    print("Evidence", root.name, flush=True)
    return root


def profile(root):
    from large_scene.run import profile as isolated
    return isolated(root, "mixar", gpu=True)


def tail(log):
    with log.open(encoding="utf-8", errors="replace") as stream:
        noise = ("UNDO_PROFILE ", "MIXAR_UNDO_ENCODE result=ok ", "UNDO_USERS errors=0")
        return list(deque((line.rstrip()[-240:] for line in stream
                           if line.strip() and not line.startswith(noise)), 15))


def measure(root, name, replay):
    start = time.monotonic()
    folder = root / name
    folder.mkdir()
    log = folder / "app.log"
    error = ""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            env = profile(Path(tmp))
            env["MIXAR_QA_OUT"] = str(folder)
            replay(folder, env, log)
    except Exception as exc:
        error = (str(exc).splitlines() or [type(exc).__name__])[-1][:200] or type(exc).__name__
        with (folder / "error.log").open("w", encoding="utf-8") as stream:
            traceback.print_exc(file=stream)
    elapsed = time.monotonic() - start
    if error:
        return True, f"FAIL {name} {elapsed:.1f}s {error}", tail(log) if log.exists() else []
    return False, f"PASS {name} {elapsed:.1f}s", []


def verdict(results):
    # Print the verdicts last, even when all four cases fail.
    for _, line, lines in results:
        for detail in lines:
            print(line.split()[1], detail)
    for _, line, _ in results:
        print(line)
    return int(any(failed for failed, _, _ in results))
