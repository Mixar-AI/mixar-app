# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The present screen's modal operator, and the Dev-only preview.

``mixar.buildmas_gift`` is started by ``core/flow.py`` once the user has left
the splash; it is INTERNAL (never in search or menus). The timer and the
modal handler bind to the host window, as the onboarding tour's do: from a
timer, ``context.window`` may be the Agent island's window.
"""

from __future__ import annotations

from bpy.props import BoolProperty
from bpy.types import Operator

from mixar.config.logging_config import get_logger

from ... import constants as C
from ...core import flow
from ...core import session as gift_session

logger = get_logger(__name__)


def _host_region():
    try:
        from mixar.modules.onboarding.core.tour import anchors
        return anchors.host_region()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Build-mas: host lookup failed: %s", exc)
        return None, None, None


class MIXAR_OT_buildmas_gift(Operator):
    """Unwrap your Build-mas present"""

    bl_idname = C.OP_GIFT
    bl_label = "Build-mas Present"
    bl_options = {'INTERNAL'}

    _timer = None
    _session = None

    @classmethod
    def poll(cls, context):
        return context.window_manager is not None and not flow.is_showing()

    def invoke(self, context, event):
        offer = flow.current_offer()
        if offer is None:
            return {'CANCELLED'}
        window, area, region = _host_region()
        if window is None:
            logger.info("Build-mas: no region to host the present")
            return {'CANCELLED'}
        session = gift_session.GiftSession(offer)
        if not session.start(window, area, region):
            return {'CANCELLED'}
        self._session = session
        wm = context.window_manager
        try:
            with context.temp_override(window=window, area=area, region=region):
                self._timer = wm.event_timer_add(C.FRAME_S, window=window)
                wm.modal_handler_add(self)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Build-mas: could not bind to the host window: %s", exc)
            session.stop("start_failed")
            self._finish(context)
            return {'CANCELLED'}
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        session = self._session
        if session is None or not session.running:
            self._finish(context)
            return {'FINISHED'}
        try:
            if event.type == 'TIMER':
                if getattr(event, "timer", None) is not None and event.timer != self._timer:
                    return {'PASS_THROUGH'}
                session.tick()
                result = 'PASS_THROUGH'
            else:
                result = session.handle_event(event)
        except Exception as exc:  # noqa: BLE001
            # Never leave a screen that eats input with nothing drawing it.
            logger.warning("Build-mas: closed after an error: %r", exc)
            session.stop("error")
            self._finish(context)
            return {'FINISHED'}
        if not session.running:
            self._finish(context)
            return {'FINISHED'}
        return {result}

    def cancel(self, context):
        # Quit, or the host window closed.
        if self._session is not None:
            self._session.stop("cancelled")
        self._finish(context)

    def _finish(self, context):
        if self._timer is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:  # noqa: BLE001
                pass
            self._timer = None


class MIXAR_OT_buildmas_preview(Operator):
    """Preview the Build-mas present with a local offer (Dev builds only)"""

    bl_idname = "mixar.buildmas_preview"
    bl_label = "Preview Build-mas Present"
    bl_options = {'INTERNAL'}

    fail: BoolProperty(name="Fail the claim", default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        try:
            from mixar.config._build_env import DEV_BYPASS_ALLOWED
        except ImportError:
            return False
        return bool(DEV_BYPASS_ALLOWED) and not flow.is_showing()

    def execute(self, context):
        if not flow.open_preview(self.fail):
            return {'CANCELLED'}
        return {'FINISHED'}


classes = (
    MIXAR_OT_buildmas_gift,
    MIXAR_OT_buildmas_preview,
)
