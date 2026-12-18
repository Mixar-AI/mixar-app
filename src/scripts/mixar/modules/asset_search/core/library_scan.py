# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Snapshot RNA on the UI thread. Keep traversal, process IO and joins off it."""

from collections import Counter
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)


def snapshot(context, *, enrolled=True):
    import bpy
    from .library_enrollment import enrolled_libraries

    libs = enrolled_libraries(context) if enrolled else context.preferences.filepaths.asset_libraries
    return tuple((lib.name, bpy.path.abspath(lib.path) if lib.path else "") for lib in libs)


def start_scan(context, *, enrolled=True):
    import bpy

    return Scan(bpy.app.binary_path, snapshot(context, enrolled=enrolled))


def read_plan(binary, roots, cancelled):
    if not roots:
        return [], []
    script = Path(__file__).with_name("scan_worker.py")
    with tempfile.TemporaryDirectory(prefix="mixar_scan_") as directory:
        work = Path(directory)
        (work / "roots.json").write_text(json.dumps(roots), encoding="utf8")
        args = [binary, "-b", "--factory-startup", "--disable-autoexec",
                "--python-exit-code", "1", "--python", str(script), "--", directory]
        with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            deadline = time.monotonic() + 600
            while proc.poll() is None:
                if cancelled.wait(0.1) or time.monotonic() > deadline:
                    proc.kill()
                    raise InterruptedError("Library scan stopped")
            if proc.returncode:
                raise RuntimeError(f"Scan worker exited with {proc.returncode}")
        return json.loads((work / "result.json").read_text(encoding="utf8"))


class Scan:
    def __init__(self, binary, roots):
        self.roots = roots
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._run, args=(binary,), daemon=True)
        self.thread.start()

    def _run(self, binary):
        try:
            self.items, self.failures = read_plan(binary, self.roots, self.cancelled)
            self.counts = Counter(item["library"] for item in self.items)
            self.metadata = [
                dict(name=i["name"], library=i["library"], blend_file=i["rel_path"])
                for i in self.items
            ]
        except Exception as exc:
            self.error = exc
            if not self.cancelled.is_set():
                logger.exception("Asset library scan failed")
        finally:
            self.done.set()

    def valid(self, context, *, enrolled=True):
        return (self.done.is_set() and not self.cancelled.is_set() and not self.error
                and self.roots == snapshot(context, enrolled=enrolled))

    def filtered(self, identities):
        if identities is None:
            return self.items
        return [item for item in self.items
                if f"{item['name']}|{item['library']}|{item['rel_path']}" in identities]
