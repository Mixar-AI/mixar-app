# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Main-thread reservations for in-process renders, including their cleanup.

The native RENDER job flag does not cover setup or result collection. Keep a
reservation across both. No waits, threads, scene references or global script
gate: callers keep their own queues and retry when acquisition returns None.
Separate headless processes have independent render state.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import threading

import bpy
from bpy.app.handlers import persistent

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)
_active = None


class RenderBusy(RuntimeError):
    """A native render or another owner still uses the render state."""


@dataclass(eq=False)
class Reservation:
    owner: str
    phase: str = "preparing"


def _main_thread():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Render reservations require the main thread")


@persistent
def _before_load(_unused, _extra=None):
    global _active
    _active = None  # No RNA access: old callbacks cannot release a new token.


# Job-thread work besides renders that evaluates a registered depsgraph. Prod
# 4.4.0 crashed in graph_id_tag_update when an agent script appended a material
# (DEG_relations_tag_update tags every registered graph) mid-bake.
_JOBS = (("OBJECT_BAKE", "bake"), ("COMPOSITE", "composite"))


def busy():
    _main_thread()
    return _active is not None or native_render_kind() is not None


def preparing_preview():
    """The script gate also covers the interval between capture and dispatch.

    Keep native_render_kind strictly about WM jobs. The timer that owns this
    reservation must still be able to see an idle renderer.
    """
    _main_thread()
    return (_active is not None and _active.phase == "preparing"
            and _active.owner.startswith("agent-preview:"))


def native_render_kind():
    """Who owns the work running on Blender's job thread, or None.

    ``preview`` (agent verification, seconds), ``scene_image`` /
    ``scene_video`` (scene_render deliverables), ``other`` (the user's F12,
    any unreserved render), else ``bake`` / ``composite`` for an
    ``INVOKE_DEFAULT`` bake or compositor job.
    """
    _main_thread()
    if not bpy.app.is_job_running("RENDER"):
        return next((kind for job, kind in _JOBS if bpy.app.is_job_running(job)), None)
    owner = _active.owner if _active is not None else ""
    if owner.startswith("agent-preview:"):
        return "preview"
    if owner.startswith("scene-render:"):
        return "scene_video" if owner.startswith("scene-render:video:") else "scene_image"
    return "other"


def acquire(owner):
    """Reserve before scene mutation; None means the caller must defer."""
    global _active
    if busy():
        return None
    if _before_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_before_load)
    _active = Reservation(owner)
    logger.debug("[RenderSlot] acquired %s", owner)
    return _active


def owns(token):
    return token is not None and token is _active


def phase(token, value):
    _main_thread()
    if not owns(token):
        raise RenderBusy("Render reservation expired")
    token.phase = value
    logger.debug("[RenderSlot] %s %s", token.owner, value)


def release(token):
    global _active
    _main_thread()
    if owns(token):
        logger.debug("[RenderSlot] released %s", token.owner)
        _active = None


@contextmanager
def reserve(owner, token=None):
    """Borrow an explicit parent's token, or own a synchronous operation."""
    _main_thread()
    borrowed = token is not None
    if borrowed:
        if not owns(token) or bpy.app.is_job_running("RENDER"):
            raise RenderBusy("Another render is already in progress")
    else:
        token = acquire(owner)
        if token is None:
            raise RenderBusy("Another render is already in progress")
    try:
        yield token
    finally:
        if not borrowed:
            release(token)
