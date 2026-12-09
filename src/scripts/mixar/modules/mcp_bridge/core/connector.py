# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local transport discovery/recovery. Never retries a submitted mutation."""

import http.client
import json
import os
import threading
import uuid

from ..constants import CLAUDE_SCENE_PATH, GENERATION_OPERATIONS_PATH, HIDE_MEDIA_ENV, HIDE_MEDIA_META
from . import discovery

MAX_BODY = 8 * 1024 * 1024
#: Tools the desktop serves itself through /ui (never the backend).
LOCAL_PREFIXES = ("mixar_ui_", "mixar_scene", "mixar_project")
REBINDS = {"mixar_scene_new", "mixar_scene_switch", "mixar_project_open"}
REPORTS_BINDING = {"mixar_ui_context", "mixar_scenes", "mixar_scene_close", *REBINDS}
#: MCP is off in Mixar's "Connect MCP" sheet: its relay stops and
#: its launcher manifest says so. "Mixar is not open" sent users (and their AI
#: app) looking for a closed app while Mixar sat open on the same screen.
DISABLED = ("MCP is turned off in Mixar. Ask the user to open Mixar's profile menu, "
            "choose \"Connect MCP\" and click Turn on beside \"MCP is off\", then try again")


class Unconfirmed(RuntimeError):
    """A tool call reached Mixar but its answer was lost: it may have run. Only
    then does the AI app's model see the call UUID, to recover it by status."""


class Refused(RuntimeError):
    """The relay answered with an error status (``status``) instead of a result."""

    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def request(record, method, path, payload=None, headers=None, timeout=10):
    try:
        body = None if payload is None else json.dumps(payload, allow_nan=False).encode()
    except ValueError:
        raise Refused("MCP request arguments must be finite JSON values", 400) from None
    if body and len(body) > MAX_BODY:
        raise Refused("MCP request exceeds the local transport limit", 413)
    conn = http.client.HTTPConnection("127.0.0.1", record["port"], timeout=timeout)
    try:
        conn.request(method, path, body=body, headers={
            "Authorization": "Bearer " + record["token"], "Content-Type": "application/json", **(headers or {})})
        response = conn.getresponse()
        raw = discovery.read_body(response, MAX_BODY)
        if len(raw) > MAX_BODY:
            raise ValueError("MCP response exceeds the local transport limit")
        if not 200 <= response.status < 300:
            try:  # The relay says why (signed out, connecting, disabled).
                reason = str(json.loads(raw)["error"])[:200]
            except (ValueError, KeyError, TypeError):
                reason = ""
            raise Refused(reason or "Mixar connector unavailable (HTTP %d)" % response.status, response.status)
        return json.loads(raw) if raw else None
    finally:
        conn.close()


def signed_in(health):
    """An app's health record says it is signed in (older apps report only "connected")."""
    return bool(health.get("signed_in", health.get("connected")))


def usable(live):
    """Of several open apps, the one an unbound connection should use, or None.

    A second Mixar (an old window still open, a production app beside a dev
    build) must not stop discovery when exactly one of them can work: prefer
    the one signed in and connected to its server, then the one signed in.
    """
    for wanted in (lambda h: signed_in(h) and h.get("connected"), signed_in):
        chosen = [(record, health) for record, health in live if wanted(health)]
        if len(chosen) == 1:
            return chosen[0]
    return None


def instances():
    found = []
    for path in discovery.discovery_directory().glob("*.json"):
        try:
            record = discovery.read_record(path)
            health = request(record, "GET", "/health", timeout=0.5)
            if health["instance_id"] == record["instance_id"]:
                found.append((record, health))
        except (OSError, ValueError, KeyError, RuntimeError, http.client.HTTPException):
            continue
    return found


class Connector:
    def __init__(self, instance=None, session=None, *, operations=False, scene_only=False):
        self.operations = operations
        self.read_only = None
        self.instance, self.session = instance, session
        self.bound_session = session
        self.owner = str(uuid.uuid4())
        self.record = None
        self.lock = threading.Lock()
        self.upstream_version = None
        self.started = False
        self.tasks = set()
        self.health = {}
        # The AI app's clientInfo; travels as _meta so Mixar can attribute usage.
        self.client = {}
        # Read once per launcher: the Claude plugin hides AI image and video generation.
        self.scene_only = scene_only
        self.backend_path = CLAUDE_SCENE_PATH if scene_only else "/mcp"
        if operations:
            self.backend_path = GENERATION_OPERATIONS_PATH
        self.hide_media = scene_only or os.environ.get(HIDE_MEDIA_ENV) == "1"

    def upstream(self, params):
        """JSON-RPC ``params`` for the backend: exactly ``params`` unless this
        launcher hides media generation, which then rides in ``_meta``."""
        if not self.hide_media:
            return params
        meta = dict(params.get("_meta") or {})
        meta[HIDE_MEDIA_META] = True
        return {**params, "_meta": meta}

    def attach(self, start=False):
        """The bound app (or the one usable app). Only a tool call (``start``)
        may open a closed Mixar: AI apps list tools whenever a session starts,
        and that must never launch Mixar."""
        with self.lock:
            if self.record is not None:
                try:
                    health = request(self.record, "GET", "/health", timeout=1)
                    if health["instance_id"] == self.record["instance_id"]:
                        self.health = health
                        return dict(self.record), health
                    raise ValueError("Desktop identity changed")
                except (OSError, ValueError, KeyError, RuntimeError, http.client.HTTPException):
                    self.record = None
                    self.upstream_version = None
            live = instances()
            candidates = [(r, h) for r, h in live if not self.instance or r["instance_id"] == self.instance]
            if not candidates and self.instance and live:
                # The bound app closed. Reopening the same saved file restores the
                # scene's session id, so that scene is safe to follow; any other
                # open app is chosen explicitly through mixar_ui_context.
                candidates = [found for found in [self._holding_scene(live)] if found]
                if not candidates:
                    raise RuntimeError(self._closed_message(live))
            if len(candidates) > 1 and not self.instance:
                candidates = [found for found in [usable(candidates)] if found] or candidates
            if len(candidates) != 1:
                from .installation import disabled, start_app, start_in_progress
                if not candidates and disabled():
                    # Both the unbound and the bound case: the bound app's relay
                    # vanishing with the switch off is the user turning MCP off
                    # mid-session, not Mixar closing or starting.
                    raise RuntimeError(DISABLED)
                if not candidates and not self.instance:
                    # Say the same thing on every attempt: Mixar is either being
                    # started (by this connection or another AI app) or it is not open.
                    first = start and not self.started
                    self.started = self.started or start
                    if not ((first and start_app()) or start_in_progress()):
                        raise RuntimeError("Mixar is not open, and no installed Mixar could be started" if start
                                           else "Mixar is not open")
                raise RuntimeError("Mixar is starting or unavailable" if not candidates else
                                   "Several Mixar applications are open; select an instance through mixar_ui_context")
            self.record, health = candidates[0]
            # Once bound, losing the process must not select another open project.
            self.instance = self.record["instance_id"]
            if self.bound_session is None:
                self.bound_session = self.session or health.get("session_id", "")
            # A successfully attached app closing later must not be resurrected.
            self.started = True
            self.health = health
            return dict(self.record), health

    def readiness(self):
        """Whether the backend's tools can be listed now: ready, signed_out,
        starting (an app launching, restoring its sign-in or not answering yet), absent (none open and
        none could be started), disabled (the user turned MCP off in Mixar),
        choose (several usable apps) or closed (the bound app closed and its
        scene is open nowhere)."""
        try:
            _, health = self.attach()
        except RuntimeError as exc:
            text = str(exc)
            if text == DISABLED:
                return "disabled", text
            if text.startswith("Several"):
                return "choose", text
            if "was closed" in text:
                return "closed", text
            if text.startswith("Mixar is not open"):
                return "absent", text
            return "starting", text
        if self.operations and health.get("generation_operations") is not True:
            return "incompatible", "Update the running Mixar app to use the per-operation connector."
        if not signed_in(health):
            if health.get("signing_in"):
                return "starting", "Mixar is restoring its sign-in"
            return "signed_out", "Mixar is open but not signed in"
        return "ready", ""

    def _sessions(self, record):
        """Session ids of the scene tabs an app has open (empty if it cannot say)."""
        message = {"jsonrpc": "2.0", "id": "rebind", "method": "tools/call",
                   "params": {"name": "mixar_scenes", "arguments": {}}}
        try:
            response = request(record, "POST", "/ui", message, {"X-Mixar-Controller-Id": self.owner}, timeout=5)
            return {scene.get("session") for scene in response["result"]["structuredContent"]["result"]["scenes"]}
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, http.client.HTTPException):
            return set()

    def _holding_scene(self, live):
        """The one open app that has this connection's scene (the same saved file reopened)."""
        if not self.bound_session:
            return None
        holding = [(record, health) for record, health in live
                   if (not self.operations or health.get("generation_operations") is True)
                   and (health.get("session_id") == self.bound_session or self.bound_session in self._sessions(record))]
        return holding[0] if len(holding) == 1 else None

    def _closed_message(self, live):
        apps = "; ".join("instance %s showing scene %r" % (record["instance_id"], health.get("scene_name", ""))
                         for record, health in live)
        return ("The Mixar app this connection used was closed, and its scene is not open in the running app "
                "(it may not have been saved). Open now: " + apps + ". To continue there, call "
                "mixar_ui_context with that instance, then mixar_scenes to pick a scene tab or "
                "mixar_scene_new; inspect the scene before editing.")

    def call(self, name, arguments, call_id):
        record, health = self.attach(start=True)
        if self.operations and health.get("generation_operations") is not True:
            raise RuntimeError("Update the running Mixar app to the build with per-operation generation tools.")
        local = name.startswith(LOCAL_PREFIXES)
        unpinned = name == "mixar_ui_context" or name.startswith(("mixar_scene", "mixar_project"))
        headers = {"X-Mixar-Controller-Id": self.owner,
                   "X-Mixar-Session-Id": "" if unpinned else self.bound_session or "",
                   "X-Mixar-Call-Id": call_id}
        if not local and self.upstream_version:
            headers["MCP-Protocol-Version"] = self.upstream_version
        # The connection's own input lease is released before anything that
        # edits or replaces the scene: backend tools and the scene-tab/project
        # tools alike (an agent that just pressed Cmd+S may open a project next).
        if self.operations and not local and self.read_only is None:
            self.catalog()  # Direct calls can precede the first tools/list.
        release = not local or name.startswith(("mixar_scene", "mixar_project"))
        if self.operations and (name in {"mixar_scenes", "mixar_projects"} or (self.read_only and name in self.read_only)):
            release = False
        if release and health.get("ui_contract"):
            # Releasing input concerns this controller, not a scene: a stale scene
            # pin (another document was opened) must reach the backend's own
            # document_changed answer instead of failing here.
            released = request(record, "POST", "/ui", {"jsonrpc": "2.0", "id": "release",
                "method": "tools/call", "params": {"name": "mixar_ui_context", "arguments": {"release": True}}},
                {**headers, "X-Mixar-Session-Id": ""}, timeout=12)
            refusal = ((released.get("result") or {}).get("structuredContent") or {}).get("result") or {}
            # Only an unfinished UI operation blocks scene work. Anything else
            # (the interface controller still starting after launch, sign-in) means
            # this connection holds no input to release.
            if (released.get("result") or {}).get("isError") and refusal.get("error_type") == "modal_active":
                raise RuntimeError(refusal.get("error") or "Finish or cancel the UI operation before using scene tools")
        meta = {"mixar/request-id": call_id, **({"mixar/client": self.client} if self.client else {})}
        message = {"jsonrpc": "2.0", "id": call_id, "method": "tools/call", "params": self.upstream({
            "name": name, "arguments": arguments, "_meta": meta})}
        # Only transport discovery retries. This request is deliberately attempted ONCE.
        try:
            response = request(record, "POST", "/ui" if local else self.backend_path, message, headers,
                               timeout=600 if not local else 35)
        except Refused as exc:
            if exc.status < 500 or exc.status == 503:
                raise  # Refused before dispatch (signed out, MCP off, connecting, rate limit).
            raise Unconfirmed(str(exc)) from exc
        except ConnectionRefusedError:
            raise  # Nothing listened, so nothing was sent.
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise Unconfirmed("Mixar's answer to this call was lost: %s"
                              % (str(exc)[:200] or type(exc).__name__)) from exc
        if not isinstance(response, dict) or "result" not in response:
            # A JSON-RPC error is a refusal before dispatch (invalid protocol
            # parameters); anything else leaves the outcome unknown.
            error = response.get("error") if isinstance(response, dict) else None
            if isinstance(error, dict):
                raise RuntimeError("Mixar rejected the tool call: %s" % str(error.get("message", ""))[:200])
            raise Unconfirmed("Mixar returned no result for this call")
        if not response["result"].get("isError") and name in REPORTS_BINDING:
            payload = response["result"]["structuredContent"]
            result = payload["result"]
            if name in REBINDS and result.get("session"):
                # A created or switched scene becomes this connection's target:
                # backend scene tools and UI actions follow it from now on.
                self.bound_session = result["session"]
            if name == "mixar_scene_close" and (result.get("closed") or {}).get("session") == self.bound_session:
                # Our tab is gone: follow the one now shown, as the drawer does.
                self.bound_session = result.get("session") or None
            if name == "mixar_scenes":
                for scene in result.get("scenes", []):
                    scene["bound"] = scene.get("session") == self.bound_session
            result["bound_session"] = self.bound_session
            response["result"]["content"][0] = {"type": "text", "text": json.dumps(payload)}
        return response["result"]

    def catalog(self):
        record, health = self.attach()
        if self.operations and health.get("generation_operations") is not True:
            raise RuntimeError("Update the running Mixar app to the build with per-operation generation tools.")
        with self.lock:
            if self.upstream_version is None:
                response = request(record, "POST", self.backend_path, {
                    "jsonrpc": "2.0", "id": "init", "method": "initialize", "params": self.upstream({
                        "protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "mixar-local-connector", "version": "1"}})})
                self.upstream_version = response["result"]["protocolVersion"]
        result, cursor = [], None
        for _ in range(20):
            response = request(record, "POST", self.backend_path, {"jsonrpc": "2.0", "id": "catalog",
                "method": "tools/list", "params": self.upstream({"cursor": cursor} if cursor else {})},
                {"MCP-Protocol-Version": self.upstream_version}, timeout=5)
            page = response["result"]
            result.extend(page["tools"])
            cursor = page.get("nextCursor")
            if not cursor:
                if self.operations:
                    self.read_only = {tool["name"] for tool in result if tool["annotations"]["readOnlyHint"]}
                return result
        raise RuntimeError("Backend tool catalog exceeded pagination bounds")

    def cancel(self, call_id=None):
        if self.record is not None:
            try:
                request(self.record, "POST", "/ui/cancel", {"jsonrpc": "2.0", "method": "cancel",
                    "params": {"call_id": call_id}}, {"X-Mixar-Controller-Id": self.owner}, timeout=2)
            except (OSError, ValueError, RuntimeError, http.client.HTTPException):
                pass  # Native lease expiry remains the final fence.
