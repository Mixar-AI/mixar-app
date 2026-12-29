# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""File-load and render telemetry (``common/analytics/stability_events.py``).

- ``scene.loaded``: every file the user opens, or the app restores, with its weight and time;
- ``render.finished``: final renders, not Mixar's own preview renders, which use a private scene.

Freezes and unclean exits come from the crash reporter's worker instead
(``crash_reports/core/freezes.py``). Headless runs report nothing.
"""

import time

import bpy
from bpy.app.handlers import persistent

_load_started = None
_render = None


def _load_source() -> str:
    try:
        from mixar.modules.session_recovery import runtime
        if runtime.is_restoring():
            return "recovery"
        from mixar.modules.space_mixie_chat.core import turn_checkpoints
        if turn_checkpoints.is_restoring():
            return "checkpoint"
    except Exception:  # noqa: BLE001 - unknown counts as a user's load
        pass
    return "user"


def _report_load(outcome: str) -> None:
    global _load_started
    started, _load_started = _load_started, None
    try:
        from mixar.modules.common.analytics.stability_events import capture_scene_loaded
        from mixar.modules.common.utils import scene_facts

        if outcome == "loaded":
            scene_facts.note_file(bpy.data.filepath)
            if not bpy.data.filepath:
                return                                # a new file, not a load
        elapsed = None if started is None else (time.monotonic() - started) * 1000
        capture_scene_loaded(scene_facts.document_facts() if outcome == "loaded" else {},
                             outcome=outcome, source=_load_source(), load_ms=elapsed, context=bpy.context)
    except Exception:  # noqa: BLE001 - telemetry never breaks a file load
        pass


@persistent
def _on_load_pre(*_unused) -> None:
    global _load_started
    _load_started = time.monotonic()


@persistent
def _on_load_post(*_unused) -> None:
    _report_load("loaded")


@persistent
def _on_load_failed(*_unused) -> None:
    _report_load("failed")


@persistent
def _on_save_post(filepath, *_unused) -> None:
    """Keep the size current. A copy (turn checkpoint, export) is not the document."""
    try:
        if filepath and filepath == bpy.data.filepath:
            from mixar.modules.common.utils import scene_facts
            scene_facts.note_file(filepath)
    except Exception:  # noqa: BLE001
        pass


@persistent
def _on_render_init(scene, *_unused) -> None:
    """Handlers of a final render run on the render thread: read here, touch nothing."""
    global _render
    _render = None
    try:
        from mixar.modules.common.render_coordinator.constants import is_internal_scene
        if scene is None or is_internal_scene(scene):
            return
        settings, cycles = scene.render, getattr(scene, "cycles", None)
        uses_cycles = settings.engine == "CYCLES" and cycles is not None
        scale = settings.resolution_percentage / 100
        _render = {
            "started": time.monotonic(), "frames": 0, "render_engine": settings.engine,
            "cycles_scene_device": cycles.device if uses_cycles else None,
            "samples": cycles.samples if uses_cycles else None,
            "width": round(settings.resolution_x * scale), "height": round(settings.resolution_y * scale),
        }
    except Exception:  # noqa: BLE001 - telemetry never breaks a render
        _render = None


@persistent
def _on_render_frame(*_unused) -> None:
    if _render is not None:
        _render["frames"] += 1


def _report_render(outcome: str) -> None:
    global _render
    render, _render = _render, None
    if render is None:
        return
    try:
        from mixar.bootstrap import crash_reports_module
        from mixar.modules.common.analytics.stability_events import capture_render_finished

        render.update(outcome=outcome, seconds=round(time.monotonic() - render["started"], 1),
                      is_animation=render["frames"] > 1)
        capture_render_finished(render, crash_reports_module.last_context())
    except Exception:  # noqa: BLE001
        pass


@persistent
def _on_render_complete(*_unused) -> None:
    _report_render("completed")


@persistent
def _on_render_cancel(*_unused) -> None:
    _report_render("cancelled")


_HANDLERS = (
    ("load_pre", _on_load_pre), ("load_post", _on_load_post), ("load_post_fail", _on_load_failed),
    ("save_post", _on_save_post), ("render_init", _on_render_init), ("render_post", _on_render_frame),
    ("render_complete", _on_render_complete), ("render_cancel", _on_render_cancel),
)


def register() -> None:
    if bpy.app.background:
        return
    for name, function in _HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if function not in handlers:
            handlers.append(function)


def unregister() -> None:
    for name, function in _HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if function in handlers:
            handlers.remove(function)
