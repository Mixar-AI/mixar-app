# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""The backend's MCP tool list, saved while Mixar is signed in.

An AI app asks for tools once, when it connects, and can only call what that
list holds. Mixar's scene tools come from the backend, which needs a signed-in
app, so the app saves the list (on enabling MCP, on each sign-in and hourly) and
the launcher serves the saved copy whenever Mixar is closed, starting, signed
out or offline. Every tool is listed up front; a call made before Mixar is
ready says why (sign in, connecting, not open), as other desktop MCP servers do.
Tool definitions only: no account data. No Blender access here.

A launcher that hides AI image and video generation (constants.HIDE_MEDIA_ENV,
the Claude plugin's) saves its own live list beside it and serves only that copy
offline; the app's hourly refresh never fetches it, so nothing changes for anyone
else.
"""

import json
import time

from .installation import _atomic, directory

FILENAME = "tools.json"
NO_MEDIA_FILENAME = "tools-no-media.json"
#: Until such a launcher has saved a live list, the full one stands in, less these.
GENERATION_TOOLS = frozenset({"enqueue_generation", "get_generation_params"})
REFRESH_SECONDS = 3600
RETRY_SECONDS = 15

_state = {"future": None, "saved_at": 0.0, "account": None, "error": None, "delay": RETRY_SECONDS}


def path(no_media=False, *, scene_only=False, operations=False):
    if operations:
        return directory() / ("operations-no-media-v1.json" if no_media else "operations-v1.json")
    if scene_only:
        return directory() / "tools-claude-scene-v1.json"
    return directory() / (NO_MEDIA_FILENAME if no_media else FILENAME)


def load(no_media=False, *, scene_only=False, operations=False):
    """The saved backend tool definitions, or None. ``no_media``: the media-free
    list, else the full one without generation."""
    tools = _read(path(no_media, scene_only=scene_only, operations=operations))
    if no_media and not (scene_only or operations) and tools is None:
        tools = [tool for tool in _read(path()) or () if tool["name"] not in GENERATION_TOOLS]
    return tools or None


def _read(file):
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tools = data.get("tools") if isinstance(data, dict) and data.get("version") == 1 else None
    if not isinstance(tools, list) or not all(isinstance(t, dict) and t.get("name") for t in tools):
        return None
    return tools or None


def save(tools, no_media=False, *, scene_only=False, operations=False):
    """Atomically replace the saved list; never fails its caller."""
    try:
        root = directory()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        _atomic(path(no_media, scene_only=scene_only, operations=operations), json.dumps({"version": 1, "saved_at": int(time.time()), "tools": tools}))
        return True
    except (OSError, TypeError, ValueError):
        return False


def fetch(context, forward):
    """The backend tool list through the app's authenticated forwarder."""
    status, response = forward({"jsonrpc": "2.0", "id": "snapshot-init", "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {},
        "clientInfo": {"name": "mixar-tool-snapshot", "version": "1"}}}, context, {})
    if status != 200 or not isinstance(response, dict) or "result" not in response:
        _state["error"] = "initialize: HTTP %s %s" % (status, str(response)[:200])
        return None
    headers = {"MCP-Protocol-Version": response["result"]["protocolVersion"]}
    tools, cursor = [], None
    for _ in range(20):
        status, response = forward({"jsonrpc": "2.0", "id": "snapshot", "method": "tools/list",
                                    "params": {"cursor": cursor} if cursor else {}}, context, headers)
        if status != 200 or not isinstance(response, dict) or "result" not in response:
            _state["error"] = "tools/list: HTTP %s %s" % (status, str(response)[:200])
            return None
        tools.extend(response["result"].get("tools") or [])
        cursor = response["result"].get("nextCursor")
        if not cursor:
            return tools
    return None


def refresh_if_due(context, forward, *, now=None):
    """Called from the app's main-thread tick: save the list on a worker thread
    once Mixar is signed in and connected, again after a new sign-in, and hourly."""
    if not (context.get("signed_in") and context.get("connected") and context.get("backend_url")):
        return False
    now = time.monotonic() if now is None else now
    account = context.get("backend_url")
    worker = _state["future"]
    if worker is not None and not worker.done():
        return False
    if _state["account"] == account and now - _state["saved_at"] < REFRESH_SECONDS:
        return False
    _state["account"], _state["saved_at"] = account, now

    def work():
        try:
            tools = fetch(dict(context), forward)
            if tools and save(tools):
                _state["error"], _state["delay"] = None, RETRY_SECONDS
                return
        except Exception as exc:  # noqa: BLE001 - a background refresh must never surface
            _state["error"] = repr(exc)[:200]
        # A backend without /api/v1/mcp or a persistent error must not be polled
        # every 15 s: back off exponentially, up to the hourly refresh.
        delay = _state["delay"]
        _state["saved_at"] = time.monotonic() - REFRESH_SECONDS + delay
        _state["delay"] = min(delay * 2, REFRESH_SECONDS)

    from mixar.modules.common.utils.threads import submit_refresh
    _state["future"] = submit_refresh(work)
    if _state["future"] is None:
        forget()
        return False
    return True


def forget():
    """A sign-out or disabled MCP: the next sign-in saves a fresh list."""
    _state["account"], _state["saved_at"], _state["delay"] = None, 0.0, RETRY_SECONDS
