# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read local engine registrations on a worker. Never contact an exited process."""

from __future__ import annotations

import glob
import json
import os
import socket
import sys

from mixar.modules.common.utils.windows_process import windows_pid_alive

UNREAL_TRANSPORT = "unreal_mcp"
SELECTION_FILE = "selected.json"


def selected_id(directory) -> str:
    """The editor the user picked in the composer's engine chip ("godot-<pid>"),
    or "" for the newest live one."""
    try:
        with open(os.path.join(directory, SELECTION_FILE), encoding="utf-8") as fh:
            return str(json.load(fh).get("id") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def select(directory, adapter_id: str) -> None:
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, SELECTION_FILE), "w", encoding="utf-8") as fh:
        json.dump({"id": adapter_id}, fh)


def _alive(pid) -> bool:
    """False only when ``pid`` is known to be gone (a killed editor's file)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError, OverflowError):
        return True
    if pid <= 0 or pid > 0xFFFFFFFF:
        return True
    if sys.platform == "win32":
        # A closed loopback port can take the entire 300 ms timeout on Windows.
        # os.kill(pid, 0) would terminate a live editor there.
        try:
            return windows_pid_alive(pid)
        except (OSError, AttributeError):
            return True  # Unknown liveness still needs the ordinary port check.
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):  # no permission, or a platform without signal 0: assume alive
        return True
    return True


def _listening(port) -> bool:
    try:
        socket.create_connection(("127.0.0.1", int(port)), timeout=0.3).close()
        return True
    except (OSError, TypeError, ValueError, OverflowError):
        return False


def adapters(directory, engine: str | None = None) -> list:
    """Live adapters, newest first. A file whose port no longer answers (an
    editor that crashed without cleaning up) is skipped, never deleted."""
    found = []
    for path in glob.glob(os.path.join(directory, "*.json")):
        if os.path.basename(path) == SELECTION_FILE:
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                info = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(info, dict) or not info.get("port"):
            continue
        # Godot's own server needs its token; Unreal's server has none.
        if not info.get("token") and info.get("transport") != UNREAL_TRANSPORT:
            continue
        if engine and info.get("engine") != engine:
            continue
        if not _alive(info.get("pid")) or not _listening(info["port"]):
            continue
        info["_path"] = path
        found.append(info)
    found.sort(key=lambda i: float(i.get("started_at") or 0), reverse=True)
    return found


def public(info: dict) -> dict:
    return {"id": f"{info.get('engine')}-{info.get('pid')}", "engine": info.get("engine"),
            "version": info.get("version"), "adapter_version": info.get("adapter_version"),
            "project_name": info.get("project_name")}
