# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Announce user-visible scenes created during one routed agent script."""

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import rpt_
from mixar.modules.mcp_bridge.constants import OPERATION_CONTEXT_KEY

from ..constants import is_internal_scene, is_lane_scene, is_non_scene_routing_session
from .message_helpers import add_agent_message

logger = get_logger(__name__)


def snapshot(session_id, agent_ctx=None):
    """Remember scene identities and the originating chat before running a tool."""
    if is_non_scene_routing_session(session_id) or (agent_ctx or {}).get(OPERATION_CONTEXT_KEY):
        return None
    try:
        scenes = bpy.data.scenes
        origin = next((s for s in scenes if s.mixie_session_id == session_id), None)
        if origin is not None and not is_lane_scene(origin) and not is_internal_scene(origin):
            return origin.session_uid, session_id, {s.session_uid for s in scenes}
    except Exception:
        logger.debug("could not snapshot scene tabs before agent script", exc_info=True)
    return None


def announce_created_scenes(before):
    """Publish surviving new scenes after the executor has restored the viewport.

    A script that raises can still have created a scene. A rename or a copy
    carrying its parent's session ID must never move the notice to that copy.
    """
    if before is None:
        return
    origin_uid, session_id, previous_uids = before
    try:
        created = [s for s in bpy.data.scenes if s.session_uid not in previous_uids
                   and not is_lane_scene(s) and not is_internal_scene(s)]
        if not created:
            return
        origin = next((s for s in bpy.data.scenes if s.session_uid == origin_uid
                       and s.mixie_session_id == session_id), None)
        if origin is None:
            return
        for scene in created:
            text = rpt_("I created “{scene}”. You can open it from Scene tabs.").format(scene=scene.name)
            add_agent_message(origin, text, local_notice=True)
        from ..ui.properties.scene_tabs_props import reveal_created_scenes
        reveal_created_scenes(origin, created)
    except Exception:  # A missing UI surface must not change the result of the script.
        logger.debug("could not announce new scene tabs", exc_info=True)
