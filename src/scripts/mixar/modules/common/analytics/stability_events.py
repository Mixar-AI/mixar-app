# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stability telemetry: freezes, sessions that did not end cleanly, file loads, renders.

- ``app.stall``: the window froze for 2 s or more (``STALL_EVENT_MS``), once per freeze.
- ``app.unclean_exit``: an earlier session never quit normally, with why (``exit_cause``).
- ``scene.loaded`` / ``render.finished``: how heavy the work was and how long it took.

Every value passes an allowlist here. The freeze log names operators and functions, but also
scenes, workspaces and functions of the user's own scripts. ``safe_cause`` keeps those on the
machine; operator ids are sent as they are in crash reports. Fail-open like all telemetry.
"""

from __future__ import annotations

import re

from .capture import capture
from .constants import (
    EVENT_RENDER_FINISHED,
    EVENT_SCENE_LOADED,
    EVENT_STALL,
    EVENT_UNCLEAN_EXIT,
)

STALL_OUTCOMES = frozenset({"recovered", "killed", "crashed"})
EXIT_CAUSES = frozenset({"crash", "freeze", "unknown"})
LOAD_OUTCOMES = frozenset({"loaded", "failed"})
LOAD_SOURCES = frozenset({"user", "recovery", "checkpoint"})
RENDER_OUTCOMES = frozenset({"completed", "cancelled"})

# Upper bounds in MB; the last band is open.
_SIZE_BANDS = ((50, "<50 MB"), (200, "50-200 MB"), (500, "200-500 MB"), (1000, "500-1000 MB"))

# Breadcrumb kinds named after an identifier in our or Blender's code.
_CODE_KINDS = frozenset({
    "op", "modal", "undo_push", "draw", "layout", "gpu", "ui", "area_refresh", "msgbus",
    "job_tick", "job_end", "job_kill", "autosave", "phase",
})
# Breadcrumb kinds named after a Python function, which may be anybody's (``bl_ext`` is where
# Blender puts installed extensions, so it does not count as ours).
_PYTHON_KINDS = frozenset({"timer", "handler", "draw_cb"})
_CODE_NAME = re.compile(r"^[A-Za-z0-9_?][A-Za-z0-9_. -]{0,63}(/[A-Z0-9_?]{1,32})?$")
_OWN_MODULE = re.compile(r"^(partial:)?(mixar|bl_ui|bl_operators|bpy|bpy_extras|_bpy_internal)\.[A-Za-z0-9_.<>]+$")
_OWN_FRAME = re.compile(r"^(mixar/[A-Za-z0-9_./-]+\.py):(\d+) ([A-Za-z0-9_<>]+)$")
_AGENT_SCRIPT = ("space_mixie_chat.core.main_thread_executor", "space_mixie_chat/core/main_thread_executor",
                 "space_mixie_chat.core.executor", "space_mixie_chat/core/executor")

# What a freeze, an exit or a render says about the machine and the open file.
_WORK_KEYS = ("file_size_mb", "file_size_band", "object_count", "viewport", "render_engine",
              "cycles_device", "cycles_scene_device", "open_tabs", "ram_gb", "gpu_vendor", "gpu_renderer")
_MACHINE_KEYS = ("os_version", "cpu_arch", "cpu_count", "ram_gb", "gpu_vendor", "gpu_renderer",
                 "gpu_driver", "gpu_backend", "cycles_device")
_TOTAL_KEYS = ("stalls_100ms", "stalls_1s", "stalls_2s", "frozen_ms", "longest_stall_ms")


def _pick(source: dict | None, keys) -> dict:
    return {key: source[key] for key in keys if (source or {}).get(key) not in (None, "")}


def size_band(size_mb) -> str | None:
    if size_mb is None:
        return None
    return next((label for ceiling, label in _SIZE_BANDS if size_mb < ceiling), ">1000 MB")


def safe_cause(kind: str, name: str) -> str:
    """``kind:name`` when the name is ours or Blender's, else only the kind."""
    kind, name = str(kind or "?"), str(name or "")
    if kind in _CODE_KINDS and _CODE_NAME.match(name):
        return f"{kind}:{name}"
    if kind in _PYTHON_KINDS:
        event, _, function = name.rpartition(":") if kind == "handler" else ("", "", name)
        shown = function if _OWN_MODULE.match(function) else "third_party"
        return f"{kind}:{event + ':' if event.isidentifier() else ''}{shown}"
    return kind if kind.isidentifier() else "?"


def own_frame(stacks) -> tuple[str, int] | None:
    """The innermost Mixar function in the captured Python stacks, as (function, line)."""
    for stack in stacks or ():
        for frame in reversed(stack.get("stack") or ()):
            match = _OWN_FRAME.match(str(frame))
            if match:
                return f"{match.group(1)} {match.group(3)}", int(match.group(2))
    return None


def runs_agent_script(names, stacks) -> bool:
    texts = [str(name) for name in names]
    for stack in stacks or ():
        texts.extend(str(frame) for frame in stack.get("stack") or ())
    return any(marker in text for marker in _AGENT_SCRIPT for text in texts)


def capture_stall(stall: dict, context: dict | None, *, crashed_session: dict | None = None) -> None:
    """One freeze (``crash_reports/core/freezes.py`` builds ``stall``). ``crashed_session`` is the
    breadcrumb of an earlier session that ended inside it."""
    outcome = stall.get("outcome")
    properties = {
        "outcome": outcome if outcome in STALL_OUTCOMES else "other",
        "duration_ms": int(stall.get("duration_ms") or 0),
        "duration_is_minimum": bool(stall.get("duration_is_minimum")),
        "cause": safe_cause(stall.get("cause_kind"), stall.get("cause_name")),
        "phase": stall.get("phase"),
        "agent_script": runs_agent_script(stall.get("names") or (), stall.get("stacks")),
        "job_running": stall.get("job_running"),
        "uptime_s": stall.get("uptime_s"),
        **_pick(context, _WORK_KEYS),
    }
    frame = own_frame(stall.get("stacks"))
    if frame:
        properties["python_function"], properties["python_line"] = frame
    if crashed_session:
        properties.update(_crashed(crashed_session))
    capture(EVENT_STALL, {key: value for key, value in properties.items() if value is not None})


def _crashed(session: dict) -> dict:
    context = session.get("context") or {}
    return {"crashed_app_session_id": str(context.get("app_session_id") or "")[:64] or None,
            "crashed_app_version": context.get("app_version")}


def capture_unclean_exit(session: dict, exit_cause: str) -> None:
    """An earlier session that never quit normally, described by its own breadcrumb."""
    context = session.get("context") or {}
    started, updated = session.get("started_at"), session.get("updated_at")
    properties = {
        "exit_cause": exit_cause if exit_cause in EXIT_CAUSES else "unknown",
        **_crashed(session),
        **_pick(context, _WORK_KEYS),
        **_pick(session.get("stalls"), _TOTAL_KEYS),
    }
    if started and updated:
        properties["seconds_to_last_sign"] = int(max(0.0, float(updated) - float(started)))
    capture(EVENT_UNCLEAN_EXIT, {key: value for key, value in properties.items() if value is not None})


def capture_scene_loaded(facts: dict, *, outcome: str, source: str, load_ms, context=None) -> None:
    capture(EVENT_SCENE_LOADED, {
        "outcome": outcome if outcome in LOAD_OUTCOMES else "failed",
        "source": source if source in LOAD_SOURCES else "user",
        "load_ms": None if load_ms is None else int(load_ms),
        **_pick(facts, ("file_size_mb", "file_size_band", "file_kind", "file_version", "object_count",
                        "mesh_count", "polygons_k", "image_count", "material_count", "library_count",
                        "scene_count")),
    }, context=context)


def capture_render_finished(render: dict, context: dict | None) -> None:
    outcome = render.get("outcome")
    capture(EVENT_RENDER_FINISHED, {
        "outcome": outcome if outcome in RENDER_OUTCOMES else "cancelled",
        **_pick(context, ("file_size_mb", "file_size_band", "object_count", "cycles_device", "ram_gb",
                          "gpu_vendor", "gpu_renderer")),
        **_pick(render, ("seconds", "render_engine", "cycles_scene_device", "samples", "width", "height",
                         "is_animation")),
    })


def machine_properties(context) -> dict:
    """The computer, for ``app.session_started``: crash and freeze rates need every session's GPU
    and memory, not only the ones that failed. Main thread."""
    try:
        from mixar.modules.common.crash_reports.core import context as crash_context
        return _pick({**crash_context.static_context(), **crash_context.snapshot(context)}, _MACHINE_KEYS)
    except Exception:  # noqa: BLE001 - optional context
        return {}
