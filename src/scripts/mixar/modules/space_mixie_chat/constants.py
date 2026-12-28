# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Space Mixie Chat Module Constants

Centralized configuration values for the Mixie Chat module.
"""

import sys
from enum import Enum

from mixar.modules.common.i18n import n_


# DEVELOPMENT MODE

# Set to True to bypass WebSocket connection and use dummy data for UI dev
DEV_MODE = False


# STARTUP

# Delay before agent connection attempts on startup (seconds)
STARTUP_DELAY_SECONDS = 1.0

# SCENE ROUTING

# The backend addresses every execute_script with a `session_id` that acts as a
# scene-routing key (backend: decorator.execute_script_on_instance / services).
# - "agent:{connection_id}" is the CONSTANT per-connection routing session used
#   for normal / sandbox mode. It intentionally matches NO scene.mixie_session_id
#   so the client follows in-script window.scene changes (active-scene follow).
# - An empty session_id has the same "no explicit scene" meaning.
# - Any OTHER non-empty session is a REAL per-scene target: either the user's
#   main scene mixie_session_id (a UUID v4 set by SessionManager.start_session)
#   or a throwaway lane scene keyed "agentlane:{parent}:{n}" (scene-build mode).
#   These MUST resolve to a scene or the script is rejected — running one against
#   the wrong (active) scene corrupts the user's work.
AGENT_ROUTING_SESSION_PREFIX = "agent:"     # non-pinned constant → active scene
AGENT_LANE_SESSION_PREFIX = "agentlane:"    # throwaway lane scene marker


def is_non_scene_routing_session(session_id: str) -> bool:
    """True for the non-pinned constant / empty routing session.

    These intentionally match no scene and follow the user's active scene.
    Every other non-empty session is a per-scene session that MUST resolve
    to a real scene or the script is rejected (see main_thread_executor).
    """
    return (not session_id) or session_id.startswith(AGENT_ROUTING_SESSION_PREFIX)


def is_lane_scene(scene) -> bool:
    """True if a scene is a throwaway agent-lane scene (never a restore target)."""
    return getattr(scene, 'mixie_session_id', '').startswith(AGENT_LANE_SESSION_PREFIX)


# Private preview-render scenes (core/render_scene.py); defined with the render
# coordinator so `common` can filter them without importing this module.
from mixar.modules.common.render_coordinator.constants import (  # noqa: E402,F401
    INTERNAL_RENDER_SCENE_PROP, is_internal_scene,
)


# SESSION STATES

class SessionState(Enum):
    """Session states for the chat workflow.

    Minimal 5-state model (no flags, all enum):
    - OFFLINE: Not connected (covers initial, disconnected, error states)
    - CONNECTING: WebSocket connection in progress
    - IDLE: Connected and ready to send messages
    - BUSY: Agent processing request (sending/receiving/executing)
    - MODIFYING: User typing modification feedback
    - AWAITING_INPUT: Agent paused on a request_user_input question
      (free-form text, choice buttons, or approval buttons)
    """
    OFFLINE = "offline"
    CONNECTING = "connecting"
    IDLE = "idle"
    BUSY = "busy"
    MODIFYING = "modifying"
    AWAITING_INPUT = "awaiting_input"


# EnumProperty items for scene.mixie_chat_state
# Must match SessionState enum values (uppercased)
SESSION_STATE_ITEMS = [
    ('OFFLINE', "Offline", "Not connected"),
    ('CONNECTING', "Connecting", "WebSocket connection in progress"),
    ('IDLE', "Idle", "Connected and ready"),
    ('BUSY', "Busy", "Agent processing request"),
    ('MODIFYING', "Modifying", "User typing modification feedback"),
    ('AWAITING_INPUT', "Awaiting Input", "Agent waiting for user input"),
]


# State labels for UI display
STATE_LABELS = {
    SessionState.OFFLINE: n_("Not Connected"),
    SessionState.CONNECTING: n_("Connecting..."),
    SessionState.IDLE: n_("Connected"),
    SessionState.BUSY: n_("Working..."),
    SessionState.MODIFYING: n_("Modifying..."),
    SessionState.AWAITING_INPUT: n_("Awaiting Input..."),
}


# JSON-RPC 2.0 METHODS (WebSocket communication)

class JSONRPCMethod:
    """JSON-RPC 2.0 method names for WebSocket communication."""
    # Client -> Server
    SYSTEM_HANDSHAKE = "system.handshake"
    SYSTEM_PING = "system.ping"

    # Server -> Client (requests - expect response)
    BLENDER_EXECUTE_SCRIPT = "blender.execute_script"
    # Liveness probe answered on the WEBSOCKET thread (never queued to the
    # main thread): the backend asks it before counting a script timeout
    # toward the "Blender stopped responding" breaker, so a long-but-healthy
    # script is distinguishable from a frozen app. Advertised in the handshake
    # as the "liveness" capability; older clients simply never answer it.
    BLENDER_LIVENESS = "blender.liveness"
    # Server -> Client (request - sandbox lifecycle; handled by the parent only)
    AGENT_SANDBOX_CONTROL = "agent.sandbox_control"
    # Server -> Client (request - relay one LLM HTTP call to the user's local
    # model server; handled off-thread, response deferred via queue_response)
    LLM_REQUEST = "llm.request"
    # Server -> Client (requests - capability-scoped local add-on workspace)
    ADDON_PROJECT_PREFIX = "addon_project."
    # Server -> Client (request - a Moodboard video as sampled frames; name
    # resolved on the main thread, decoded off-thread, reply deferred)
    MOODBOARD_VIEW_VIDEO = "moodboard.view_video"
    # Server -> Client (requests - harness v3 execution protocol: activate /
    # bind_task / status / commit / revoke; handled on the main thread by
    # mixar.modules.common.agent_execution.handlers, replies deferred)
    AGENT_EXECUTION_PREFIX = "agent.execution."

    # Server -> Client (notifications - no response)
    AGENT_TOOL_START = "agent.tool_start"
    AGENT_TOOL_EXECUTING = "agent.tool_executing"
    AGENT_TOOL_END = "agent.tool_end"
    # Server -> Client (notifications): a backend-started turn of an open run
    # (a "wake-up") streamed over the socket instead of an agent event response.
    # `event` carries exactly one agent event payload dict; `seq` restarts at 0 per
    # turn, so (turn_id, seq) is the dedupe key. Handled by core/turn_events.
    AGENT_TURN_STARTED = "agent.turn.started"
    AGENT_TURN_EVENT = "agent.turn.event"
    AGENT_TURN_ENDED = "agent.turn.ended"

    # Server -> Client (notifications push)
    NOTIFICATIONS_PUSH = "notifications.push"
    JOB_UPDATE = "job.update"
    # Client -> Server (notification RPC)
    NOTIFICATIONS_SYNC = "notifications.sync"
    NOTIFICATIONS_MARK_READ = "notifications.mark_read"
    NOTIFICATIONS_GET_UNREAD = "notifications.get_unread"
    JOB_SYNC = "job.sync"
    JOB_GET = "job.get"
    # Client -> Server (request - received:true acknowledgement): terminal outcome of
    # ONE generation the agent enqueued through a client operator. The client
    # owns submit/poll/download/import, so it is the only party that knows the
    # final object / image names — this is what saves the agent from polling.
    # The backend dispatcher drops "agent.*" notifications, hence the
    # "generation." namespace. Sent by job_queue/core/agent_results.py.
    GENERATION_AGENT_RESULT = "generation.agent_result"


# JSON-RPC ERROR CODES

class JSONRPCErrorCode:
    """Standard and custom JSON-RPC 2.0 error codes."""
    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603
    SERVER_ERROR = -32000
    CONNECTION_ERROR = -32001
    TIMEOUT_ERROR = -32002
    HANDLER_ERROR = -32003
    NOT_AUTHENTICATED = -32004
    INVALID_CONNECTION = -32005
    BLENDER_ERROR = -32006


# WEBSOCKET CLOSE CODES

# Custom WebSocket close code for authentication failure
WS_CLOSE_AUTH_FAILED = 4001

# Disconnect reason the WS client passes to on_disconnected when it stops
# reconnecting because authentication failed. connection_manager treats this
# reason as TERMINAL (wipe all scene states to OFFLINE); every other reason
# is a transient drop the client auto-reconnects from, which must preserve
# active turn states (see SessionManager.on_transport_disconnect).
DISCONNECT_REASON_AUTH_FAILED = "Authentication failed - please login again"


# WEBSOCKET CONFIGURATION DEFAULTS

DEFAULT_WS_URL_TEMPLATE = "/api/agent/ws"
DEFAULT_RECONNECT_DELAY = 1.0
DEFAULT_MAX_RECONNECT_DELAY = 30.0
DEFAULT_PING_INTERVAL = 15.0

# AGENT FEEDBACK


# Feedback submission lifecycle shown inline on the rated message.
# Values are mirrored in C++ (mixie_chat_feedback.cc) — keep in sync.
FEEDBACK_STATUS_IDLE = 0
FEEDBACK_STATUS_SENDING = 1
FEEDBACK_STATUS_RECEIVED = 2
FEEDBACK_STATUS_FAILED = 3

# CONNECTION MANAGER SETTINGS


# WebSocket liveness: the client pings every ~15s and the server answers, so
# a healthy connection always receives SOMETHING within this window. Zero
# inbound traffic for this long means the TCP connection silently died
# (network drop, sleep/resume, NAT rebind) — sends still "succeed" into the
# kernel buffer on such a zombie, so only the recv side can detect it. On
# expiry the client PROBES first (see below) and tears the socket down only
# if the probe also gets no answer, then auto-reconnects.
WS_LIVENESS_TIMEOUT = 45.0

# Liveness grace probe: the receive thread starves whenever Blender's main
# thread holds the GIL through a long script/render, so on wake the liveness
# window can be expired even though the server kept the connection healthy
# the whole time (it tolerates long pong gaps precisely for this case). On
# expiry the client first sends a ping and waits this long for ANY inbound
# traffic before declaring the link dead — a genuinely dead TCP connection
# still tears down at WS_LIVENESS_TIMEOUT + this grace (~50s), while a
# GIL-starved wake-up proves the link alive within ~1s and carries on.
WS_LIVENESS_PROBE_GRACE = 5.0

# Unanswered-command probe: the server answers a command (chat, input,
# cancel, …) within ~100 ms of receiving it, and pings run on their own lane
# there, so a command with no answer AND no inbound traffic this long after
# its frame left the client means the path probably died under it. The
# client probes at once instead of waiting out WS_LIVENESS_TIMEOUT, so a lost
# message is resent ~15 s after the send, not ~76 s (socket_liveness.py).
WS_ACK_TIMEOUT = 8.0

# Patience for a path that keeps stalling: each socket torn down because a
# reply did not come in time doubles the unanswered-command window and its
# probe grace for this session, up to this factor (8 s + 5 s becomes 24 s +
# 15 s, still inside the idle watchdog). A long-haul path (prod 2026-10-25,
# Shanghai → us-west-1) stalled its downstream 13–30 s at a time while the
# server kept reading every frame; the fixed 13 s tore down a live socket
# every ~35 s, and each reconnect replayed the turn into the same stall.
WS_ACK_PATIENCE_MAX = 3.0

# Each span this long with no unanswered probe steps the patience down one
# level (3 -> 1.5 -> 1): a path that only stalls now and then keeps what holds
# its sockets up, a recovered one is back to resending lost commands fast.
WS_ACK_PATIENCE_RESET_S = 300.0

# The slowest uplink still treated as alive: every frame sent holds the fast
# probes off for size / this rate (a 250 KB image ~16 s), since a local proxy
# or TLS-inspecting antivirus can swallow a frame at once and upload it slowly
# where the kernel's send backlog cannot show it (socket_liveness.uploaded).
WS_ACK_MIN_UPLINK_BPS = 16_000

# UI transport-staleness threshold: how long recv may be silent before the
# status surfaces (bubble pill, chat header) stop implying a healthy
# connection. A healthy connection carries at least a pong per ~15s ping, so
# ping interval + 5s grace of silence almost certainly means the network is
# gone — the pill flips to Reconnecting/Disconnected here (~5–20s after the
# drop) instead of waiting out the full teardown watchdog above. Deliberately
# a SEPARATE, earlier threshold: send-gating keeps using is_connected because
# a false "down" there would drop work, while a false "down" on a label is
# just a few seconds of pessimistic UI. Must stay well below
# WS_LIVENESS_TIMEOUT and above DEFAULT_PING_INTERVAL.
WS_UI_STALE_THRESHOLD = 20.0


# UI CONSTANTS

CHAT_PLACEHOLDER_TEXT = "Chat messages will appear here..."
CHAT_INPUT_PLACEHOLDER = "Type your message..."

# PROPERTY DEFAULTS

CHAT_INPUT_DEFAULT = ""
# RNA buffer of the composer (scene.mixie_chat_input, the quick prompt and the
# Refine stash). Blender's ``maxlen`` is a BYTE count: the draft holds at
# most CHAT_INPUT_MAXLEN UTF-8 bytes (measured live on the 5.2 fork) and the
# text editor silently refuses keystrokes past that. Sized to the chat-history
# ``text`` slot (65536) and well under MAX_MESSAGE_LENGTH, the send-time wire
# check, so rules + draft can never overflow a send. No C++ buffer is sized
# from this value: the bubble reads the draft through clamped
# ``read_string_prop`` calls into its own fixed tails. Byte-aware clamping and
# the "draft is full" check live in core/composer_limit.py.
CHAT_INPUT_MAXLEN = 65536

# Project rules (scene.mixie_chat_rules) — persisted in the file and
# prepended to the first message of every new chat session. Bounded well
# below MAX_MESSAGE_LENGTH so rules + user prompt can never overflow.
# Must stay in lockstep with RULES_TEXT_MAX / the rules_text buffer in
# the C++ overlay (mixie_chat_rules_intern.hh / mixie_chat_layout_data.hh).
CHAT_RULES_MAXLEN = 10000
# Serialized store has a separate allowance for stable IDs and JSON escaping.
# Match the backend snapshot envelope (65536 bytes / 512 entries per scope).
CHAT_RULES_STORE_MAXLEN = 65537
CHAT_RULES_MAX_ENTRIES = 512

# '@' MENTION AUTOCOMPLETE

# Max suggestion rows in the dropdown. Must match FOOTER_MENTION_MAX_ROWS in
# mixie_chat_footer_constants.hh — the C++ dropdown never draws more rows.
MENTION_MAX_ITEMS = 6

# Max published query length in bytes (leading '@' included). Must match
# MENTION_QUERY_MAX in mixie_chat_footer_constants.hh.
MENTION_QUERY_MAXLEN = 96

# Max replacement text length. The C++ accept path reads insert_text into a
# 320-byte buffer (MIXIE_MENTION_INSERT_SIZE) and refuses longer values.
MENTION_INSERT_MAXLEN = 300

# SCRIBBLE (STYLUS HANDWRITING INPUT)

# Caps on one ink commit, frozen in lockstep with the C++ ink overlay
# (INK_JSON_MAX / CHAT_INK_MAX_STROKES / CHAT_INK_MAX_POINTS in
# mixie_chat_ink_intern.hh, which static_asserts the last two). C++ enforces
# them while capturing; Python re-checks because the two halves ship in the
# same binary today but a stale payload from a skewed build must be
# rejected, not rasterized.
#
# The byte cap is derived from the point cap, NOT chosen: one serialized
# point is up to ~17 bytes ("[3840,2160,0.88],"), so a full 4096-point page
# reaches ~70 KB. Sizing this below INK_JSON_MAX would make a densely
# written page serialize fine on the C++ side and then be thrown away here,
# losing the user's handwriting with no way to get it back.
SCRIBBLE_COMMIT_MAXLEN = 98304
SCRIBBLE_MAX_STROKES = 64
SCRIBBLE_MAX_POINTS = 4096

# Idle delay after the last pen-up before C++ dispatches mixie_chat.ink_commit.
# Informational mirror of the C++ wmTimer (INK_IDLE_COMMIT_SEC) — Python never
# waits on it. Short on purpose: with on-device recognition this pause IS most
# of the delay between lifting the pen and seeing text.
SCRIBBLE_IDLE_COMMIT_MS = 450

# Recognition requests allowed on the wire at once. Each round trip sits at
# the model's ~1 s floor, and a continuous writer commits a batch every
# pause; with one slot the composer falls a full round trip further behind
# the pen at every pause. Text still enters the composer strictly in written
# order (core/scribble.py holds an early result until its predecessors
# land). Three: the shorter idle commit produces batches faster than two
# backend slots drain them; more only adds requests that then wait on each
# other's order.
SCRIBBLE_MAX_IN_FLIGHT = 3

# Longest edge (px) of the ink bounding box in the rasterized PNG. Small
# writing is upscaled to this too: the recognizer reads pixels, not strokes.
SCRIBBLE_RASTER_MAX_EDGE = 1280

# Blank margin around the ink in the rasterized PNG, in output pixels.
# Handwriting pushed flush against the frame reads worse.
SCRIBBLE_RASTER_PADDING = 24

# Floor on BOTH output dimensions of the rasterized PNG. Frozen contract
# with the backend: core/validators.validate_image 400-rejects any upload
# under 64x64 before the recognition handler runs, and a thin stroke batch
# (a single dash, one vertical bar) otherwise scales to a sliver — e.g.
# 2000x2 px of ink pads and scales to ~1280x31. The minor axis is padded
# out to this floor with the ink centred.
SCRIBBLE_RASTER_MIN_EDGE = 64

# Tail of the current composer text sent as the recognition hint — advisory
# context so a continued sentence is transcribed in keeping with what is
# already typed.
SCRIBBLE_HINT_TAIL_CHARS = 200

# On-device recognition (core/scribble_local.py; macOS Vision via the C++
# mixie_chat.ink_recognize_local operator). Every batch is read locally
# first — a few hundred ms, offline — and goes to the backend only when the
# local reading is refused, fails, or is below this confidence. Empty local
# text is never accepted: that is exactly the batch the stronger model
# should see.
SCRIBBLE_LOCAL_MIN_CONFIDENCE = 0.5
# Poll period of the result pump while local batches are outstanding.
SCRIBBLE_LOCAL_POLL_S = 0.03
# A local batch that has not come back by then is failed and sent to the
# backend, so a hung recogniser can never hang the composer. Measured Vision
# round trips are 0.1-0.6 s on Apple silicon.
SCRIBBLE_LOCAL_TIMEOUT_S = 1.5

# How the local copy of the ink is FRAMED for the platform recogniser. The
# app's raster scales the ink's longest edge to 1280 px for the vision LLM;
# Vision's text recogniser refuses a one- or two-glyph batch drawn 300+ px
# tall (line art, not text) and read the same ink perfectly once it was a
# ~120 px text line with page margins around it — while two- and three-line
# blocks at that total height still read line by line. So the local copy is
# the ink scaled DOWN (never up) to this line height, capped at this width,
# pasted on a white page with these margins.
SCRIBBLE_LOCAL_LINE_HEIGHT_PX = 120
SCRIBBLE_LOCAL_MAX_WIDTH_PX = 1400
SCRIBBLE_LOCAL_PAGE_PAD_X = 160
SCRIBBLE_LOCAL_PAGE_PAD_Y = 120

# VOICE INPUT CONSTANTS
# Platforms whose GHOST layer implements the Mixar_Speech* helpers
# (GHOST_MixarSpeechCocoa.mm). An ALLOWLIST, like the bubble's window
# controls: a platform earns Voice by having someone write its recogniser,
# and the operator is not even registered elsewhere, so no surface can draw
# a dead microphone.
VOICE_INPUT_SUPPORTED = sys.platform in {"darwin", "win32"}

# Recogniser event kinds — lockstep with SpeechEventKind in
# GHOST_MixarSpeechCocoa.mm.
VOICE_EVENT_LISTENING = 1
VOICE_EVENT_PARTIAL = 2
VOICE_EVENT_FINAL = 3
VOICE_EVENT_STOPPED = 4
VOICE_EVENT_ERROR = 5
VOICE_EVENT_DENIED = 6

# Poll period of the event pump while a session is up.
VOICE_EVENT_POLL_S = 0.05
# After Stop, how long to wait for the recogniser's own STOPPED (which
# follows its final transcription) before finishing with what we have.
VOICE_STOP_GRACE_S = 2.0
# Longest dictation session; the recogniser's own limit is about a minute.
VOICE_MAX_SESSION_S = 180.0
# Cloud recording limits come from ready; startup has its own permission/auth
# budget. Session grace includes the 35-second final wait plus transport slack.
VOICE_STARTUP_TIMEOUT_S = 240.0
VOICE_FINAL_TIMEOUT_S = 35.0
VOICE_SESSION_GRACE_S = 40.0
VOICE_BUFFER_SECONDS = 20
# Stable toast id for permission / failure notices (re-pushing replaces).
VOICE_TOAST_ID = "voice_input"
VOICE_TOAST_TTL_MS = 5000

# IMAGE ATTACHMENT CONSTANTS

# Ceiling on the SOURCE file a user may attach. Attachments are downscaled and
# JPEG re-encoded before upload (core/attachment_compression.py), so this no
# longer bounds what goes on the wire — it only stops absurd inputs. 10 MB
# rejected ordinary 48 MP phone photos outright ("File too large") even though
# they compress to a few hundred KB; decode cost is bounded by MAX_DECODE_PIXELS
# in the compressor, not by this.
MAX_IMAGE_SIZE_MB = 25
MAX_IMAGE_SIZE_BYTES = MAX_IMAGE_SIZE_MB * 1024 * 1024
SUPPORTED_IMAGE_FORMATS = {'.png', '.jpg', '.jpeg', '.bmp', '.tiff', '.tif', '.webp'}
# Movie containers the moodboard accepts. The agent chat has no video content
# part on the wire (agent.chat carries image_url data URLs only): a video is
# never an image PILL. The picker and the drop route one to a context-file chip
# instead (context_folder.core.files); this message is what a restored legacy
# video pill and the encoder still show.
VIDEO_FILE_FORMATS = {
    '.avi', '.avs', '.divx', '.dv', '.flc', '.flv', '.gif', '.m2t', '.m2ts',
    '.m2v', '.m4v', '.mkv', '.mov', '.movie', '.mp4', '.mpeg', '.mpg', '.mpg2',
    '.mts', '.mv', '.mxf', '.ogg', '.ogv', '.r3d', '.ts', '.vob', '.webm',
    '.wmv', '.xvid',
}
VIDEO_ATTACHMENT_REJECTED = n_("Attach the video as a file: videos become context the agent can watch")
THUMBNAIL_SIZE = (128, 128)
MAX_ATTACHMENTS_PER_MESSAGE = 10

# Security: Maximum image dimensions to prevent memory exhaustion attacks
# 16384x16384 is a reasonable max (common GPU texture limit)
MAX_IMAGE_DIMENSION = 16384

# MESSAGE LENGTH LIMITS

# Maximum length for chat messages to prevent memory/performance issues
MAX_MESSAGE_LENGTH = 100000  # 100KB of text

# CHAT HISTORY ARCHIVE (core/chat_history.py)

# "New Chat" archives the current conversation to ~/.mixar/chat_history/
# instead of destroying it. Oldest sessions beyond this cap are pruned.
MAX_ARCHIVED_SESSIONS = 30
# Titles shown in the history popover — first line of the first user message.
CHAT_HISTORY_TITLE_MAXLEN = 48
# Per-session cap on image files copied into ~/.mixar/chat_media/<session>/.
# Beyond this, remaining images keep their original (possibly temp) paths.
CHAT_HISTORY_MEDIA_MAX_BYTES = 50 * 1024 * 1024

# TIMER / EXECUTION CONSTANTS

# Timer interval for agent event queue processing (~60fps for short content)
TIMER_INTERVAL = 1 / 60  # ~0.016s

# Longest a render_viewport(quality="final") tool call is held open waiting for
# its native preview job (core/preview_deferral.py); the job itself keeps going.
PREVIEW_DEFERRED_MAX_S = 240.0

# Undo checkpoints for agent-executed scripts.
#
# Agent scripts run from a bpy.app.timers tick, whose context carries no
# window, and ed.undo_push polls ED_operator_screenactive (window + screen).
# The bare push therefore failed and was silently swallowed: an agent turn
# used to get NO undo checkpoint at all ("undo the texturing and revert to
# the default model" was unservable). The executor now retries the push
# inside a borrowed window, so checkpoints actually exist — and their
# granularity/cost is governed here.
#
# AGENT_UNDO_GROUP_PER_TURN
#   True (default since 2026-09-29): one checkpoint per agent turn — the
#   pre-turn state, pushed before the turn's first script — so one Ctrl-Z
#   reverts what the agent did this turn and NO checkpoint captures a
#   half-done turn. A mid-turn checkpoint of an orchestrated turn holds a
#   worker lane scene and a pre-merge object set; undoing to it resurrected
#   the lane, moved the window into it and crashed the depsgraph on the
#   replaced objects (prod 4.1.2, 2026-09-29; lab notes in mixar-backend
#   docs/agent/parallel-scene-tabs). Per-tab undo will bring finer steps back.
#   False: every script gets its own checkpoint (bounded by the cap below).
# Turn boundaries come from queue_processor: begin_agent_turn on the first
# streamed event, end_agent_turn on stream complete/error (and on abort /
# tab close / file load / undo handlers), so a checkpoint-less turn cannot
# leak into the next one. The closing "Mixie Chat Turn" step is pushed only
# on complete / error / replay-unavailable / Abort (checkpoint=True), never
# from tab close, load_pre or the undo/redo handlers.
AGENT_UNDO_GROUP_PER_TURN = True

# Read-only tools: no undo checkpoint and the turn does not count as having
# run, so chat-only turns leave no no-op steps. NOT render_gate.READ_ONLY_TOOLS
# (that set includes render_scene_*, which write data).
AGENT_UNDO_NEUTRAL_TOOLS = frozenset({
    "_scene_digest", "_wait_generation_poll", "_detect_views_poll",
    "_await_generation_image", "poll_generation", "get_all_queue_status",
    "list_scene_meshes", "list_rules", "list_moodboard_images",
    "get_paint_layer_stack", "get_paint_channels", "inspect_moodboard_image",
    "game_guide", "game_status", "game_playtest_status", "game_publish_status",
})

# The agent's verification render (``render_viewport``: the final render and
# the inspection preview). It renders a snapshot in a background worker, or a
# private scene copy whose temporary settings and rig are undone on every exit,
# so the user's document is unchanged: no undo checkpoint, no turn mark, and no
# before/after scene diff (two full walks of every object and its animation on
# the main thread, which reported the in-process rig's ``_rv_*`` objects as
# created). NOT render_gate.READ_ONLY_TOOLS: the native fallback adds a scene.
AGENT_RENDER_TOOLS = frozenset({"render_viewport"})

# Per-script checkpoints are capped per turn. Blender keeps U.undosteps
# (32 by default) memfile steps, so an uncapped long turn would evict the
# pre-turn checkpoint — the one that must survive so Ctrl-Z can return to the
# scene as it was before the agent touched it. The first push of a turn is
# always that pre-turn state (execute() pushes BEFORE running the script);
# once the cap is reached later scripts stop pushing and share the last
# checkpoint. Only successful pushes count, so a failed push is retried by
# the next script.
AGENT_UNDO_MAX_CHECKPOINTS_PER_TURN = 8

# SLOT EVENT PROCESSING

# Maximum content.append (streaming text) events processed per timer tick.
# Higher = text drains faster, but each tick takes longer (blocks main loop).
# 8 events/tick at 60fps ≈ 480 tokens/sec — well above Claude's output rate.
STREAMING_BATCH_LIMIT = 8

# Prefix for temporary placeholder bubble IDs (optimistic UI loading indicator).
# Used in chat_ops.py (creation) and slot_processor.py (cleanup).
TEMP_PLACEHOLDER_PREFIX = "temp_placeholder_"
LOCAL_NOTICE_PREFIX = "local-notice:"
# The notice with the Play game button (core/game_notice.py).
PLAY_NOTICE_PREFIX = LOCAL_NOTICE_PREFIX + "play-game:"


def is_agent_reply(message) -> bool:
    """Client notices share the agent's side of the chat but own no tool activity or feedback."""
    bubble_id = getattr(message, "bubble_id", "") or ""
    return getattr(message, "sender", "") == "AGENT" and not bubble_id.startswith(
        (LOCAL_NOTICE_PREFIX, TEMP_PLACEHOLDER_PREFIX))

# Let a synchronous tool or final response remain readable between draw frames.
CAT_ACTIVITY_HOLD_SECONDS = 0.9
MANUAL_SCENE_NAME_PROP = "mixar_scene_name_manual"

SOUND_FEEDBACK_TIMING = (0.20, 1.20, 0.22)  # Expand, hold, collapse.
SOUND_FEEDBACK_WIDTHS = (1.8, 6.0)
