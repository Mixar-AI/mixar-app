# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Product telemetry limits and event names."""

BATCH_SIZE = 50
FLUSH_INTERVAL_SECONDS = 10.0
MAX_QUEUE_SIZE = 1000
MAX_PROPERTIES = 32
SHUTDOWN_TIMEOUT_SECONDS = 2.0

EVENT_OPERATOR = "product.operator"
EVENT_ISLAND_TAB = "ui.island_tab_changed"
EVENT_UI_ACTION = "ui.action"
EVENT_GENERATION_ATTEMPT = "generation.attempted"
EVENT_GENERATION_DISPATCH = "generation.dispatch_result"
EVENT_MOODBOARD_PANEL = "moodboard.panel_changed"
EVENT_MOODBOARD_SIDEBAR = "moodboard.sidebar_toggled"
EVENT_CHAT_MODE = "agent.mode_changed"
EVENT_CHAT_HISTORY = "agent.history_toggled"
EVENT_MESSAGE_SENT = "agent.message_sent"
# The composer buffer (CHAT_INPUT_MAXLEN) was hit: a draft could not grow.
EVENT_COMPOSER_CAP_HIT = "agent.composer_cap_hit"
EVENT_BUBBLE_STATE = "agent_bubble.state_changed"
EVENT_BUBBLE_EXPAND = "agent_bubble.expand_toggled"
EVENT_EXPORT = "export.completed"
EVENT_EXPORT_INITIATED = "export.initiated"
EVENT_IMPORT_INITIATED = "import.initiated"
EVENT_WEB_PUBLISH_STARTED = "web_publish.started"
EVENT_WEB_PUBLISH_FINISHED = "web_publish.finished"
EVENT_SESSION_STARTED = "app.session_started"
EVENT_SESSION_ENDED = "app.session_ended"
EVENT_TELEMETRY_ENABLED = "telemetry.enabled"
EVENT_MCP_TOOL = "mcp.tool_called"
EVENT_UI_MODE = "workspace.mode_changed"
EVENT_WORKSPACE = "workspace.switched"
EVENT_DRAFT_ABANDONED = "moodboard.draft_abandoned"
EVENT_OUTPUT_LANDED = "generation.output_landed"
EVENT_GENERATION_REJECTED = "generation.rejected"
# The video-narrated onboarding tour (onboarding/core/tour); its steps are
# beat ids.
EVENT_TOUR_STARTED = "onboarding.tour_started"
EVENT_TOUR_STEP = "onboarding.tour_step"
EVENT_TOUR_FINISHED = "onboarding.tour_finished"
# The per-device onboarding_seen.json could not be read/parsed or written
# (op + exception type name only; the tour fails open).
EVENT_ONBOARDING_SEEN_STATE_ERROR = "onboarding.seen_state_error"
EVENT_UPDATE_DOWNLOAD = "update.download_finished"
EVENT_UPDATE_STARTED = "update.install_started"
EVENT_UPDATE_RESULT = "update.install_result"
# A launch quit because a helper was still installing an update.
EVENT_UPDATE_BLOCKED = "update.blocked_mid_install"
# The whole-window out-of-credits banner: what opened it, and what the user
# chose (UPGRADE / REFER / CREATOR / DISMISS).
EVENT_CREDITS_BANNER_SHOWN = "credits.banner_shown"
EVENT_CREDITS_BANNER_ACTION = "credits.banner_action"
# Crash recovery (analytics/recovery_events.py): session_recovery.<stage>.
EVENT_SESSION_RECOVERY_PREFIX = "session_recovery."
# Freezes, unclean exits, file loads and renders (analytics/stability_events.py).
EVENT_STALL = "app.stall"
EVENT_UNCLEAN_EXIT = "app.unclean_exit"
EVENT_SCENE_LOADED = "scene.loaded"
EVENT_RENDER_FINISHED = "render.finished"

# generation.rejected only fires when an undo / delete lands within this
# many seconds of a generation or agent output arriving in the scene.
REJECTION_WINDOW_SECONDS = 60.0

# Workspace names can be user-authored; anything outside this allowlist is
# reported as "custom" so a personal workspace name never leaves the machine.
WORKSPACE_NAME_ALLOWLIST = frozenset({
    "Zen Mode",
    "AI Mode",
    "Layout",
    "Modeling",
    "Sculpting",
    "UV Editing",
    "Texture Paint",
    "Texturing",
    "Shading",
    "Animation",
    "Rendering",
    "Compositing",
    "Geometry Nodes",
    "Scripting",
    "2D Animation",
    "2D Full Canvas",
})

# Production showed 91% of product.operator traffic was repeated machinery,
# not deliberate user actions; keep these implementation helpers out entirely.
# bubble_header_drag is a modal driver whose meaningful outcome (pill toggle)
# is already reported as agent_bubble.state_changed.
IGNORED_OPERATORS = frozenset({
    # Native drawer -> Python capture bridge; it already emits one ui.action.
    "mixie_chat.track_scene_drawer_open",
    "notification.toast_hover",
    # Fires success=false on every actionless toast click — chrome, not usage.
    "notification.toast_click",
    "mixie_chat.prune_render_cache",
    "mixar_byok.fetch_models_catalog",
    "mixar_byok.fetch_state",
    "mixar.agent_viewport_block",
    "mixar.history_before_edit",
    "mixar.bubble_block_context_menu",
    "mixar.bubble_header_drag",
    # The tour modal: one long-running operator whose funnel is the
    # onboarding.tour_* events.
    "mixar.onboarding_tour",
    # The out-of-credits banner's choices: the credits.banner_* events.
    "mixar.credits_banner_action",
})
