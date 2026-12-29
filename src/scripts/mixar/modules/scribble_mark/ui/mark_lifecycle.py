# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Release session-only feedback, draw handlers and recognition on load.
"""

from __future__ import annotations

import bpy
from bpy.app.handlers import persistent

from mixar.config.logging_config import get_logger
from mixar.modules.scribble_mark.core import overlay

logger = get_logger(__name__)


@persistent
def _on_load_post(_dummy):
    """Tear down any freeze the outgoing file left behind."""
    try:
        from mixar.modules.common.notifications.core.qa_targets import overlay_providers
        from mixar.modules.scribble_mark.core import feedback, feedback_draw
        overlay_providers.discard(feedback_draw.qa_targets)
        feedback.reset()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble mark: could not reset the modal guard: %s", exc)

    try:
        overlay.remove()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble mark: could not remove the overlay: %s", exc)

    try:
        wm = getattr(bpy.context, "window_manager", None)
        if wm is not None and getattr(wm, "mixar_feedback_armed", False):
            wm.mixar_feedback_armed = False
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble mark: could not clear the armed flag: %s", exc)

    # The chat half's recognition queue is Python module state too: a batch
    # in flight for the OLD file must not append its text into the new one.
    try:
        from mixar.modules.space_mixie_chat.core import scribble

        scribble.reset_state()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble: could not reset the handwriting queue: %s", exc)


def register():
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)


def unregister():
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    # Disabling the add-on mid-freeze must not leave a handler painting into
    # a viewport whose operators no longer exist.
    try:
        overlay.remove()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Scribble mark: overlay teardown on unregister: %s", exc)
