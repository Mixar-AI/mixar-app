# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""game_engine module constants (contract: ``docs/modules/game-engine.md``)."""

# Advertised in the agent handshake; the backend gates its game tools on it.
CAPABILITY = "game_engine_v1"

MANIFEST_FORMAT = "mixar.game/1"
# Used only when ``runtime.json`` does not name the version.
ENGINE_VERSION = "0.1.0"

# The one custom property on a Scene (the game document) and on an Object (its
# components and tags), both JSON strings.
DATA_KEY = "mixar_game"

# The build folder (section 2). The backend's play host has the same limits.
MAX_FILES = 64
FILE_NAME_PATTERN = r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$"
MAX_BUILD_BYTES = 200 * 1024 * 1024
INDEX_FILE = "index.html"
MANIFEST_FILE = "game.json"
SCENE_FILE = "scene.glb"
TEMPLATE_FILE = "index.template.html"
RUNTIME_INDEX_FILE = "runtime.json"
RUNTIME_DIRECTORY = "runtime"
# Without these nothing runs, whatever ``runtime.json`` says.
REQUIRED_RUNTIME_FILES = (
    "engine.js", "three.core.js", "three.webgpu.js", "three.tsl.js", "rapier.js",
    TEMPLATE_FILE,
)

SCRIPT_NAME_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"
MAX_SCRIPT_BYTES = 200 * 1024
MAX_SCRIPTS = 40
TITLE_MAX_LENGTH = 100
DESCRIPTION_MAX_LENGTH = 2000

# Export: the shared lane with its own profile (``export_presets.PROFILES``).
EXPORT_PROFILE = "web_game"
EXPORT_VIA = "game_engine"
EXPORT_TOOL = "build_game"

# Build folders: ``<user datafiles>/mixar/games/<build id>``.
BUILDS_SUBDIR = "mixar/games"
KEEP_BUILDS = 4
# A build this young may still be uploading or being played: never pruned.
PRUNE_MIN_AGE_SECONDS = 15 * 60

# What a browser game can afford; over these the agent gets a warning.
TRIANGLE_WARNING = 1_500_000
COLLIDER_TRIANGLE_WARNING = 300_000
OBJECT_COLLIDER_TRIANGLE_WARNING = 100_000
TEXTURE_SIZE_WARNING = 4096
TEXTURE_PIXELS_WARNING = 24 * 2048 * 2048

DEFAULT_BACKGROUND = "#0F0F0F"
DEFAULT_ACCENT = "#7F9B78"
