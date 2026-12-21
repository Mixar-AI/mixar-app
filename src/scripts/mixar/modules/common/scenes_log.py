# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``[SCENES]`` client ledger for the parallel-scene-tabs work.

One INFO line per scene event in the app log, grep-able by tag and session id,
plus a per-session JSONL dossier under ``~/.mixar/scenes-dossier/<session_id>/``
(override the root with ``MIXAR_SCENES_DOSSIER_DIR``; set it to ``0`` to disable)
so a failing tab can be read from the filesystem. Lives in ``common`` so both the chat add-on and
``common/agent_execution`` can log. The backend writes the same record shape
(``modules/agent/diagnostics/scenes.py``) and
``scripts/scenes_dossier.sh`` merges both by time.

Events: ``route.pin`` / ``route.restore`` / ``route.reject``, ``tab.new``,
``tab.switch``, ``tab.close.<step>``, ``cards.clear`` / ``cards.settle``,
``sweep.lane``, ``commit.target``, ``gen.deliver``, ``undo.banner``,
``poll.start`` / ``poll.stop``.

Never raises.
"""

from __future__ import annotations

import atexit
import json
import queue
import threading
import os
import time
from typing import Any

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)

TAG = "[SCENES]"
_DOSSIER_FILE = "events.jsonl"
_UNROUTED = "_unrouted"
_SAFE_ID = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_:.")


def session_of(scene: Any) -> str:
    """The chat session id tagged on a scene, or ``""``."""
    if scene is None:
        return ""
    try:
        sid = getattr(scene, "mixie_session_id", "") or ""
        if not sid:
            getter = getattr(scene, "get", None)
            sid = getter("mixie_session_id", "") if callable(getter) else ""
        return str(sid or "")
    except Exception:  # noqa: BLE001
        return ""


def dossier_root() -> str:
    override = os.environ.get("MIXAR_SCENES_DOSSIER_DIR")
    if override is not None:
        return "" if override.strip() in ("", "0", "off") else override
    return os.path.join(os.path.expanduser("~"), ".mixar", "scenes-dossier")


def _fmt(value: Any) -> str:
    text = str(value)
    if " " in text or "=" in text or not text:
        return json.dumps(text)
    return text


def slog(event: str, scene: Any = None, session_id: str | None = None, **fields: Any) -> None:
    """Log one ``[SCENES]`` line and append it to the session's dossier."""
    try:
        sid = str(session_id or session_of(scene))
        scene_name = getattr(scene, "name", None) if scene is not None else None
        parts = [f"{TAG} event={event}", f"session={sid or '-'}"]
        if scene_name:
            parts.append(f"scene={_fmt(scene_name)}")
        parts.extend(f"{key}={_fmt(value)}" for key, value in fields.items())
        # Snapshot on the producer. Neither mutable fields nor RNA references
        # may escape to the writer, and ts must measure the event, not disk lag.
        root = dossier_root()
        record = {"ts": time.time(), "side": "client", "event": event,
                  "session_id": sid, "scene": scene_name, **fields}
        line = json.dumps(record, default=str) if root else ""
        _pending.put_nowait((" ".join(parts), root, sid, line))
    except Exception:
        # Diagnostic overload or malformed fields must never hold up execution.
        pass


def _safe_folder_id(root: str, sid: str) -> bool:
    """Is ``sid`` a single folder name under ``root``?

    The id comes from ``scene.mixie_session_id``, a property saved in the
    .blend, so a crafted file controls it. `.` is legal inside an id; dots
    alone ("..") would join to the parent. `:` is legal too (lane ids are
    ``agentlane:{parent}:{n}``), but a single letter before the first colon
    is a Windows drive ("D:x", "D:.."), which ``ntpath.join`` treats as a
    path of its own; an absolute id likewise. The joined path is checked to
    still lie inside ``root``, whatever the platform's join rules.
    """
    if not sid or (set(sid) - _SAFE_ID) or not sid.strip("."):
        return False
    head, sep, _tail = sid.partition(":")
    if sep and len(head) == 1:
        return False
    if os.path.isabs(sid) or os.path.splitdrive(sid)[0]:
        return False
    try:
        root_abs = os.path.abspath(root)
        joined = os.path.abspath(os.path.join(root_abs, sid))
        return os.path.commonpath([root_abs, joined]) == root_abs and joined != root_abs
    except ValueError:
        return False


def _append_dossier(root: str, sid: str, line: str) -> None:
    folder = os.path.join(root, sid if _safe_folder_id(root, sid) else _UNROUTED)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, _DOSSIER_FILE), "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _write_loop() -> None:
    while True:
        item = _pending.get()
        try:
            if item is None:
                return
            message, root, sid, line = item
            try:
                logger.info(message)
            except Exception:
                pass
            if root:
                _append_dossier(root, sid, line)
        except Exception:
            # A bad path or unavailable volume must not kill the writer.
            pass
        finally:
            _pending.task_done()


def _shutdown() -> None:
    try:
        _pending.put_nowait(None)
    except queue.Full:
        return
    _writer.join(timeout=0.5)


# One FIFO across UI and socket producers. Do not start a thread per event or
# wait for a slow disk when the bounded queue is full.
_pending = queue.Queue(maxsize=512)
_writer = threading.Thread(target=_write_loop, name="mixar-scene-log", daemon=True)
try:
    _writer.start()
except RuntimeError:
    pass  # Diagnostics are optional even when threads are unavailable.
else:
    atexit.register(_shutdown)
