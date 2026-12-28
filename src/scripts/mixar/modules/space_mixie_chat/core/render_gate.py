# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent scripts do not run while a render runs on Blender's job thread.

An ``INVOKE_DEFAULT`` render (agent preview, scene_render, the user's F12)
evaluates a depsgraph that is registered with the open file, so a main-thread
script that adds, removes or edits data tags that graph while the job thread
rebuilds and evaluates it. 4.1.1 crashed in ``graph_tag_ids_for_visible_update``
mid-video when moodboard inspection created and removed a temporary image.

A bake (``OBJECT_BAKE``) or compositor job (``COMPOSITE``) does the same on the
job thread: prod 4.4.0 crashed in ``graph_id_tag_update`` when an agent script
appended a material (``DEG_relations_tag_update`` tags every registered graph)
while the agent's own bake was still running. Those jobs are refused alike,
as ``render_kind`` ``bake`` / ``composite`` (``render_coordinator.busy()``
covers them for every other caller too).

The executor answers such a script with ``render_in_progress`` immediately. It
never holds the queue (3.4.2's hold stalled every turn): the refusal names the
render so the backend can wait out a short preview and tell the user about a
long one. See docs/render-job-contract.md.
"""

from typing import Optional

from mixar.config.logging_config import get_logger
from mixar.modules.common.agent_execution import pump
from mixar.modules.common.render_coordinator import core as render_slot

logger = get_logger(__name__)

ERROR_TYPE = "render_in_progress"

# Tools whose client scripts only read, so they cannot tag the render's graph.
READ_ONLY_TOOLS = frozenset({
    "list_moodboard_images",
    # Encodes through attachment_compression.encode_blend_image_jpeg, which
    # creates no datablock.
    "inspect_moodboard_image",
    # Replay and busy are answered before scene_render writes anything.
    "render_scene_image",
    "render_scene_video",
    # The orchestrator's scene digest, sent at the start of every turn.
    "_scene_digest",
    # Reconciles an uncertain workspace publication without cleanup or edits.
    "_workspace_status",
    # Generation polling reads the Python job queues or moodboard props.
    "_wait_generation_poll",
    "_detect_views_poll",
    "_await_generation_image",  # the inspect_moodboard_image script
    "poll_generation",
    "get_all_queue_status",
    "list_scene_meshes",
    "list_rules",
    "get_paint_layer_stack",
    "get_paint_channels",
    # The game engine's guide, scene data and playtest / publish state.
    "game_guide",
    "game_status",
    "game_playtest_status",
    "game_publish_status",
})

_RENDERS = {
    "preview": "an agent preview render",
    "scene_image": "a scene image render",
    "scene_video": "a scene video render",
    "other": "a render",
    "bake": "a bake",
    "composite": "a compositor job",
}

def refusal(tool_name: str) -> Optional[dict]:
    """The failure result for a script that must wait for the render, else None."""
    if tool_name in READ_ONLY_TOOLS:
        return None
    kind = render_slot.native_render_kind()
    if kind is None:
        if not render_slot.preparing_preview():
            return None
        kind = "preview"
    return {
        "success": False,
        "error": (f"Blender is running {_RENDERS[kind]}; scene scripts are refused "
                  "until it finishes or is cancelled. Nothing was executed."),
        "error_type": ERROR_TYPE,
        "render_kind": kind,
    }


def refuse_during_render(req) -> bool:
    """Answer ``req`` with the refusal and return True while a render runs."""
    result = refusal(req.tool_name)
    if result is None:
        return False
    logger.info("Refusing %s (id: %s): %s render running",
                req.tool_name, req.request_id, result["render_kind"])
    from .jsonrpc_client import get_jsonrpc_client
    pump.respond(get_jsonrpc_client(), req, result)
    return True
