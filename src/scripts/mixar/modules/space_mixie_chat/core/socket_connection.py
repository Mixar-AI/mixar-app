# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
JSON-RPC 2.0 WebSocket client for Blender agent communication.

Handles bidirectional RPC:
- Connection with handshake (system.handshake)
- Keep-alive pings (system.ping)
- Script execution requests from server (blender.execute_script)
- Tool lifecycle notifications (agent.tool_start, agent.tool_end)
"""

import json
from mixar.config.logging_config import get_logger
import time
from queue import Empty
from typing import Optional

from ..constants import DISCONNECT_REASON_AUTH_FAILED, JSONRPCMethod
from .jsonrpc_frames import (
    HANDSHAKE_AUTH_FAILED,
    HANDSHAKE_OK,
    HANDSHAKE_TRANSIENT,
    reconnect_sleep,
    server_retry_after,
    wait_for_handshake,
)

try:
    import websocket
except ImportError:
    websocket = None

logger = get_logger(__name__)


class SocketConnection:
    def _run_loop(self) -> None:
        """Main loop running in background thread."""
        while self._running.is_set():
            self._diag.begin(attempt=self._failed_sockets, waited_s=self._last_wait_s)
            try:
                if self._do_connect():
                    self._receive_loop()
            except Exception as e:
                logger.error(f"JSON-RPC run loop error: {e}")
                self._diag.end('run_loop_error', e)
            # The receive loop left because someone else dropped the socket
            # (writer, backpressure, consent) — they recorded why; else say so.
            self._diag.end('receive_loop_exit')
            if self._diag.current is not None and self._diag.current.phase != 'connected':
                self._failed_sockets += 1  # never got as far as a working socket

            # A receive error leaves the socket open; close it so the server
            # ends this connection now, not at its own liveness timeout.
            if self._ws is not None:
                try:
                    self._ws.shutdown()
                except Exception:
                    pass
            from mixar.modules.mcp_bridge.core.lease import invalidate_transport
            invalidate_transport(self)
            if self._reauth_stop:
                self._reauth_stop.set()
                self._reauth_stop = None
            if self._writer:
                self._writer[0].set()
                self._writer[1].join(timeout=11)
                self._writer = None
            # Handle disconnection
            self._connected = False
            self._handshake_complete = False

            # Clear pending callbacks to prevent stale responses from leaking
            with self._pending_lock:
                callbacks = list(self._pending_callbacks.values())
                self._pending_callbacks.clear()
                self._pending_deadlines.clear()
                self._awaiting_ack.clear()
            for callback in callbacks:
                try:
                    callback({"code": -32020, "message": "Connection lost; delivery is uncertain",
                              "data": {"uncertain": True, "disconnected": True}})
                except Exception:
                    logger.debug("Disconnected request callback failed", exc_info=True)

            # Drain stale outbound messages to prevent them leaking into a new session
            drained = 0
            while not self._outbound.empty():
                try:
                    self._outbound.get_nowait()
                    drained += 1
                except Empty:
                    break
            if drained:
                logger.info(f"Cleared {drained} stale outbound messages on disconnect")

            if self._on_disconnected:
                try:
                    self._on_disconnected("Connection lost")
                except Exception as e:
                    logger.error(f"Error in on_disconnected callback: {e}")

            if self._running.is_set():
                # A 1013 close ("capacity; retry in Ns") sets the floor; every
                # wait is jittered so clients never reconnect in lockstep.
                # Jitter touches the sleep only, never the backoff itself.
                retry_after = getattr(self, "_server_retry_after", None)
                self._server_retry_after = None
                delay = reconnect_sleep(self._current_delay, retry_after)
                logger.info(f"Reconnecting in {delay:.1f}s...")
                self._last_wait_s = delay
                time.sleep(delay)
                self._current_delay = min(
                    self._current_delay * 2, self._max_reconnect_delay
                )

    def _note_server_close(self, close_code, reason="") -> None:
        """Record a server close; a 1013 sets the next reconnect's floor."""
        retry_after = server_retry_after(close_code, reason)
        if retry_after is not None:
            self._server_retry_after = retry_after

    def _do_connect(self) -> bool:
        """Establish connection and perform handshake.

        Returns False on ANY failure; the run loop retries after its backoff
        unless this method cleared ``_running``. Only a confirmed auth
        rejection whose token refresh is not retryable stops the loop — a
        backend that is down or still warming up produces connection
        errors, handshake timeouts and non-4001 closes, none of which are
        auth failures and all of which must keep the loop alive so the
        client reconnects by itself once the backend is back.
        """
        token = None
        try:
            logger.info(f"Connecting to {self.ws_url}")

            # Get auth token - after a confirmed auth rejection, refresh it
            # first (an access token that expired during an outage is the
            # common case) and stop only when the refresh path says a
            # retry can never help.
            token = self._token_getter() if self._token_getter else None
            if self._auth.failure_count > 0:
                refreshed, refresh_retryable = self._try_refresh_token()
                if refreshed:
                    token = refreshed
                if self._auth.should_stop(refresh_retryable):
                    self._diag.end('auth_stopped', failures=self._auth.failure_count)
                    if self._on_disconnected:
                        self._on_disconnected(DISCONNECT_REASON_AUTH_FAILED)
                    self._running.clear()
                    return False
            headers = [f"Authorization: Bearer {token}"] if token else []
            # Extend the "Share Usage Data" toggle to the backend's
            # server-side ws-connect/agent telemetry. Guarded: an
            # analytics failure must never block the connection.
            try:
                from mixar.modules.common.analytics.preferences import (
                    is_enabled as _telemetry_enabled,
                )
                headers.append(
                    f"x-telemetry-consent: {'1' if _telemetry_enabled() else '0'}"
                )
            except Exception:
                pass
            # The interface language, read once per connection: the agent
            # falls back to it when the user's own language is unclear.
            try:
                from mixar.modules.common.i18n import ui_locale
                headers.append(f"X-Mixar-Locale: {ui_locale()}")
            except Exception:
                pass
            # The build's version on the upgrade itself (the handshake's
            # addon_version comes later): during a backend blue/green deploy
            # the load balancer routes a client version to the fleet built for
            # it by this header, so the socket must land on the same fleet as
            # the REST calls.
            try:
                from mixar.modules.common.api.client_version import client_version_headers
                headers.extend(f"{k}: {v}" for k, v in client_version_headers().items())
            except Exception:
                pass

            if not token:
                logger.warning("No auth token available - connection may fail")

            self._ws = websocket.create_connection(
                self.ws_url, timeout=10, header=headers
            )
            self._connected = True
            self._diag.phase('handshake')

            # Perform handshake. The backoff delay and auth-failure counter
            # are only reset AFTER the handshake succeeds: resetting them on
            # bare TCP/WS connect meant a server that accepts the upgrade but
            # rejects the token was retried in a tight ~1s loop forever
            # (failure count wiped each cycle, so max_failures never tripped).
            outcome = self._perform_handshake()
            if outcome != HANDSHAKE_OK:
                self._diag.end('handshake_failed', outcome=outcome)
                try:
                    self._ws.close()
                except Exception:
                    pass
                self._connected = False
                if outcome == HANDSHAKE_AUTH_FAILED:
                    # The server said so explicitly (close 4001 or a
                    # NOT_AUTHENTICATED reply). A timeout or any other
                    # close is NOT counted: it used to be, and three of
                    # them during a backend restart stopped the loop for
                    # good.
                    self._auth.record_failure(token)
                    self._current_delay = self._auth.retry_delay(
                        self._current_delay
                    )
                    logger.warning(
                        f"Handshake rejected (auth), attempt "
                        f"{self._auth.failure_count}; retrying in "
                        f"{self._current_delay:.0f}s after a token refresh"
                    )
                return False

            self._socket_token = token
            self._handshake_complete = True
            self._failed_sockets = 0
            if self._archive_sync:
                self._archive_sync.stop()
                self._archive_sync = None
            if self.agent_history_supported:
                from ...common.agent_history.core.sync import ArchiveSync
                self._archive_sync = ArchiveSync(self)
                self._archive_sync.start()
            self._current_delay = self._reconnect_delay
            self._auth.reset()
            self._last_ping_time = time.time()
            self._last_recv_time = time.time()
            self._last_reply_time = time.time()
            self._liveness_probe_started = None
            self._send_backlog = None
            self._last_send_progress = 0.0
            self._upload_clear_at = 0.0
            self._patience_since = time.monotonic()

            self._ws.settimeout(10.0)
            self._diag.phase('connected')
            from .socket_writer import start_writer
            self._writer = start_writer(self)
            from .socket_reauth import start_reauth
            self._reauth_stop = start_reauth(self, token)
            if self._on_connected:
                try:
                    self._on_connected()
                except Exception as e:
                    logger.error(f"Error in on_connected callback: {e}")

            logger.info("JSON-RPC WebSocket connected and authenticated")
            return True

        except websocket.WebSocketException as e:
            # ``status_code`` is the HTTP status of a refused upgrade. Only
            # 401/403 mean the credentials were rejected; a 502/503 from the
            # load balancer while the backend is down is a plain retry.
            status_code = getattr(e, 'status_code', None)
            self._diag.end('connect_failed', e, http_status=status_code)
            if status_code in (401, 403):
                self._auth.record_failure(token)
                self._current_delay = self._auth.retry_delay(self._current_delay)
                logger.error(
                    f"WebSocket upgrade refused with HTTP {status_code}, "
                    f"auth attempt {self._auth.failure_count}: {e}"
                )
                self._connected = False
                return False
            logger.warning(f"Connection failed: {e}")
            self._connected = False
            return False
        except Exception as e:
            logger.warning(f"Connection failed: {e}")
            self._diag.end('connect_failed', e)
            self._connected = False
            return False

    def _try_refresh_token(self) -> tuple[Optional[str], bool]:
        """Attempt to refresh the access token.

        Returns ``(new_token_or_None, retryable)``. ``retryable`` is False
        only when the refresh itself was rejected (401/403 — the tokens are
        deleted by then) or there is no refresh token: a later attempt can
        never succeed without a new login. A transport error or 5xx keeps
        it True — the backend may simply not be back yet.
        """
        try:
            from ...auth.core.auth import refresh_access_token, get_access_token
            result = refresh_access_token(rejected_token=self._auth.last_failed_token)
            if result.get("success"):
                logger.info("Token refreshed successfully before reconnect")
                return get_access_token(), True
            retryable = bool(result.get("retryable", True))
            logger.warning(
                f"Token refresh failed: {result.get('message')} "
                f"(retryable={retryable})"
            )
            return None, retryable
        except Exception as e:
            logger.warning(f"Token refresh error: {e}")
        return None, True

    def _perform_handshake(self) -> str:
        """Send the handshake and wait for the reply.

        Returns a HANDSHAKE_* outcome. Only HANDSHAKE_AUTH_FAILED counts
        toward the auth backoff; a timeout, a non-4001 close or a malformed
        reply is HANDSHAKE_TRANSIENT and just retries (jsonrpc_frames).
        """
        from ...addon_project.constants import CAPABILITY as ADDON_PROJECT_CAPABILITY
        from ...addon_project.constants import TESTS_CAPABILITY as ADDON_PROJECT_TESTS_CAPABILITY
        from ...addon_project.constants import VERIFY_CAPABILITY as ADDON_PROJECT_VERIFY_CAPABILITY
        from ...mcp_bridge.constants import CAPABILITY as MCP_CAPABILITY, CLAUDE_SCENE_CAPABILITY, GENERATION_OPERATIONS_CAPABILITY
        from ...context_folder.constants import CAPABILITY as CONTEXT_FOLDER_CAPABILITY
        from ...context_folder.constants import VIDEO_CAPABILITY as CONTEXT_FOLDER_VIDEO_CAPABILITY
        from ...context_folder.constants import PDF_CAPABILITY as CONTEXT_FOLDER_PDF_CAPABILITY
        from ...context_folder.constants import SCENE_CAPABILITY as CONTEXT_FOLDER_SCENE_CAPABILITY
        from ...context_folder.core import pdf as context_folder_pdf
        from ...moodboard.constants import VIDEO_CAPABILITY as MOODBOARD_VIDEO_CAPABILITY
        from ...game_engine.constants import CAPABILITY as GAME_ENGINE_CAPABILITY
        from ...scene_render.constants import CALLBACKS_CAPABILITY as SCENE_RENDER_CALLBACKS_CAPABILITY
        from ...common.agent_execution.script_time_limit import CAPABILITY as SCRIPT_TIME_LIMIT_CAPABILITY
        from .engine_connect import ENGINE_LINK_CAPABILITY
        from .game_target import CAPABILITY as GAME_TARGET_CAPABILITY
        from .engine_mcp import ENGINE_MCP_CAPABILITY
        from .machine_info import machine_block

        request_id = f"handshake_{self._next_request_id()}"

        params = {
            # Omitted (not sent as a placeholder) when the build's version is
            # unknown: the backend then judges the stored users.client_version.
            **{
                key: value
                for key, value in (
                    ("blender_version", self._blender_version),
                    ("addon_version", self._addon_version),
                )
                if value
            },
            # "local_llm": this client can execute llm.request relays against
            # a local model server (modules/local_models) — the backend only
            # sends them when the user's BYOK provider is "local".
            "capabilities": [
                "agent_history_v1",
                # Image bytes by HTTP reference; sync frames stay small.
                "agent_history_v2",
                # agent.history_read filters (roles/tools/order/offset): the
                # backend lists the user's own messages from the first one on.
                "agent_history_query_v1",
                "script_execution",
                # Prepared terrain imports plus mesh_bounds/linked_scatter.
                # The backend gates these APIs on the connected instance.
                "forest_runtime_v1",
                "terrain_raycast_v1",
                "inspection_preview_v1",
                "inspection_jpeg85_v1",
                "final_preview_jpeg85_v1",
                # Splats are built-in objects: engine="splat" captures go
                # through the ordinary native preview, never KIRI.
                "native_splats_v1",
                "notifications",
                "local_llm",
                # Client answers blender.liveness on the WS thread; the
                # backend only probes instances that advertise it (older
                # clients would silently never reply).
                "liveness",
                *([MCP_CAPABILITY, CLAUDE_SCENE_CAPABILITY, GENERATION_OPERATIONS_CAPABILITY] if not self._role else []),
                *(["mixar_ui_v1"] if not self._role else []),
                # engine.* tools through the composer's engine chip; the
                # chip shows only when the server lists it back.
                *([ENGINE_LINK_CAPABILITY] if not self._role else []),
                # Unreal's editor toolsets passed through (engine_mcp).
                *([ENGINE_MCP_CAPABILITY] if not self._role else []),
                ADDON_PROJECT_CAPABILITY,
                ADDON_PROJECT_TESTS_CAPABILITY,
                ADDON_PROJECT_VERIFY_CAPABILITY,
                # context_folder.* reads of the folders a chat attached.
                CONTEXT_FOLDER_CAPABILITY,
                # context_folder.view_video: this build decodes folder videos.
                CONTEXT_FOLDER_VIDEO_CAPABILITY,
                # PDF text through context_folder.read/search, pages through
                # context_folder.view_pdf_pages: only when pypdfium2 imports.
                *([CONTEXT_FOLDER_PDF_CAPABILITY] if context_folder_pdf.available() else []),
                # inspect/view/query an attached .mixar/.blend in the background
                # worker; import_folder_file takes names for scene files.
                CONTEXT_FOLDER_SCENE_CAPABILITY,
                # moodboard.view_video: the agent reviews board videos as frames.
                MOODBOARD_VIDEO_CAPABILITY,
                # mixar.scene_render_start accepts agent_ref_json and reports
                # the render's terminal outcome as generation.agent_result.
                SCENE_RENDER_CALLBACKS_CAPABILITY,
                # The game_* tools: this client builds, plays and publishes games.
                GAME_ENGINE_CAPABILITY,
                # set_game_target: the composer chip names what is being built.
                GAME_TARGET_CAPABILITY,
                # blender.execute_script frames may carry params["envelope"]
                # (harness v3 task envelope); this client parses and carries
                # it. Task ADMISSION on it is negotiated by later capabilities.
                "exec_envelope_v3",
                # A raw script is stopped 10 s after its envelope deadline.
                SCRIPT_TIME_LIMIT_CAPABILITY,
                # Harness v3 execution protocol bundle (agent.execution.*):
                # task bindings, operation receipts (SQLite journal), native
                # artifact append, document epoch, runtime question routing.
                "task_binding_v1",
                "operation_receipts_v1",
                "native_artifacts_v1",
                "document_epoch_v1",
                "runtime_questions_v1",
            ],
            # Physical resources of THIS machine. The backend sizes the agent's
            # scene geometry budget from it (a Cycles render of a scene that
            # outgrew the RAM is what the OS kills); a client that omits it is
            # assumed to be a 16 GB machine.
            "machine": machine_block(),
        }
        # How the earlier sockets ended (socket_diagnostics.py); this one's
        # number lets the server join its own disconnect line to the report.
        reports = self._diag.pending_reports()
        if self._diag.current is not None:
            params["socket_seq"] = self._diag.current.seq
            # How this socket came to be: attempt, backoff, time since the
            # previous one ended (client monotonic clock — no skew).
            params["reconnect"] = self._diag.reconnect()
        if reports:
            params["connection_reports"] = reports
        # Anti-abuse device signal (one trial per machine); best-effort
        if self._device_id:
            params["device_id"] = self._device_id
        # A headless sandbox identifies itself so the backend can route a
        # create_model sub-build to it (parent_instance_id -> this connection).
        if self._role:
            params["role"] = self._role
            params["parent_instance_id"] = self._parent_instance_id
        handshake = {
            "jsonrpc": "2.0",
            "method": JSONRPCMethod.SYSTEM_HANDSHAKE,
            "id": request_id,
            "params": params,
        }

        self.agent_ws_supported = False
        self.agent_history_supported = False
        self.agent_history_blobs_by_reference = False
        self.agent_attachments_by_reference = False
        self._ws.send(json.dumps(handshake))

        try:
            outcome, detail = wait_for_handshake(
                self._ws, timeout=10.0,
                result_sink=self._set_server_capabilities,
                close_sink=self._note_server_close,
            )
        except Exception as e:
            logger.warning(f"Handshake error: {e} - transient, will retry")
            return HANDSHAKE_TRANSIENT
        if outcome == HANDSHAKE_OK:
            logger.info("Handshake successful")
            self._diag.acknowledge(reports)
        elif outcome == HANDSHAKE_AUTH_FAILED:
            logger.error(f"Handshake rejected: {detail}")
        else:
            logger.warning(f"Handshake not answered: {detail} - will retry")
        return outcome

    def _set_server_capabilities(self, result):
        self.agent_ws_supported = bool(result.get('agent_ws_v1'))
        capabilities = result.get('server_capabilities', [])
        self.agent_history_supported = 'agent_history_v1' in capabilities
        self.agent_history_blobs_by_reference = 'agent_history_v2' in capabilities
        # Chat images upload over HTTP; commands carry references (attachment_upload).
        self.agent_attachments_by_reference = 'agent_attachments_v1' in capabilities
        # The engine chip; kept across a reconnect (only a reply changes it).
        from .engine_connect import set_server_capabilities
        set_server_capabilities(capabilities)
        # Whether .mixar/.blend may be sent as the "scene" folder kind.
        from mixar.modules.context_folder.core import server_support
        server_support.set_server_capabilities(capabilities)
