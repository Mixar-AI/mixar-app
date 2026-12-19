# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which backend tools an MCP session lists, and the status mixar_ui_context reports.

An AI app asks for tools once, when it connects. Every tool is listed up front:
the live backend list when Mixar is ready, otherwise the copy the app saved
while signed in (tool_snapshot). Nothing waits for Mixar. A call made before
Mixar is ready returns why (sign in, connecting, not open) and the agent tries
again; mixar_ui_context reports the same as ``scene_tools`` + ``next_step``.
"""

import asyncio

from . import tool_snapshot
from .connector import Refused

CATALOG_TIMEOUT_SECONDS = 7

# Model-visible: names no AI app, only the steps any of them offers.
RECONNECT = ("ask the user to reconnect the mixar MCP server in their AI app (its /mcp command or MCP "
             "settings), or to start a new session")
NEXT_STEPS = {
    "available": "",
    "incompatible": "This Mixar desktop or its backend lacks the required scene tools. Reconnect after both are updated.",
    "reconnect": "The scene tools were not available when this session started; " + RECONNECT + ".",
    "signed_out": "Ask the user to sign in to Mixar, then try again.",
    "starting": "Mixar is starting; wait a moment and try again.",
    "absent": "Mixar is not open; ask the user to open Mixar and sign in, then try again.",
    "disabled": ("MCP is turned off in Mixar; ask the user to click Turn on beside \"MCP is off\" in "
                 "\"Connect MCP\" from Mixar's profile menu, then try again."),
    "connecting": "Mixar is signed in but still connecting to its server; wait a moment and try again.",
    "choose": "Several Mixar apps are open; call mixar_ui_context with one of their instance ids.",
    "closed": "The Mixar app this connection used was closed; call mixar_ui_context to choose a running one.",
}


async def fetch_tools(connector):
    """(backend tools or None, readiness): live when Mixar is ready, else the saved
    copy (the media-free one when this launcher hides media generation)."""
    check = getattr(connector, "readiness", lambda: ("ready", ""))
    no_media = getattr(connector, "hide_media", False)
    scene_only = getattr(connector, "scene_only", False)
    operations = getattr(connector, "operations", False)
    state, _ = await asyncio.to_thread(check)
    if state == "incompatible":
        return None, state
    if state == "ready":
        try:
            tools = await asyncio.wait_for(asyncio.to_thread(connector.catalog), CATALOG_TIMEOUT_SECONDS)
        except (OSError, ValueError, KeyError, RuntimeError, TimeoutError) as exc:
            if (scene_only or operations) and isinstance(exc, Refused) and exc.status == 404:
                return None, "incompatible"
            state = "connecting"
        else:
            await asyncio.to_thread(tool_snapshot.save, tools, no_media, scene_only=scene_only, operations=operations)  # The freshest list for the next session.
            return tools, state
    return await asyncio.to_thread(tool_snapshot.load, no_media, scene_only=scene_only, operations=operations), state


def scene_tools(listed, readiness, health):
    """Is scene work possible in this session, and if not, what should the user do?"""
    if readiness == "ready" and not health.get("connected"):
        status = "connecting"
    elif readiness == "ready":
        status = "available" if listed else "reconnect"
    else:
        status = readiness
    return {"scene_tools": status, "next_step": NEXT_STEPS.get(status, "")}
