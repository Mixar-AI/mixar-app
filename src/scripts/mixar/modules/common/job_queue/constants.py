# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Constants for the job queue framework."""

# Client-side ceiling on the waiting-for-the-backend phase. It must stay >= the
# backend's own budgets (job_queue_configs: default_queue_timeout_s +
# default_execution_timeout_s), or the client cancels a job the user has already
# paid for while the backend is still working on it.
MAX_POLL_DURATION = 3600.0  # 60 minutes

# Maximum consecutive poll errors before marking job as FAILED
MAX_CONSECUTIVE_POLL_ERRORS = 5

# Auth watcher poll interval (seconds)
AUTH_RETRY_INTERVAL_S = 5.0

# Feature keys
FEATURE_IMAGE_TO_3D_PRO = "image_to_3d_pro"
FEATURE_RETOPOLOGY = "retopology"
FEATURE_ANIMATE = "animate"
FEATURE_SCENE_GEN_HP = "scene_gen_hp"
FEATURE_SCENE_GEN_LP = "scene_gen_lp"
FEATURE_HUNYUAN_RAPID = "hunyuan_rapid"
FEATURE_HUNYUAN_PART = "hunyuan_part"
FEATURE_HUNYUAN_UV = "hunyuan_uv"
FEATURE_MODEL_3D = "model_3d"
FEATURE_IMAGEGEN = "imagegen"
FEATURE_VIDEO_GEN = "video_gen"
# Video Upscale (FLUX Video Upscale on fal) — one source movie in, an upscaled
# movie out. Its own queue bucket so the Video Gen footer never reports an
# upscale as a generation in progress.
FEATURE_VIDEO_UPSCALE = "video_upscale"
# Image Upscale (Topaz on fal) — one Moodboard still in, an upscaled still out.
FEATURE_IMAGE_UPSCALE = "image_upscale"
FEATURE_LOOKDEV360 = "lookdev360"
# PBR Generation (Tripo /v3/models/texture) — client queue bucket. Distinct
# from FEATURE_LOOKDEV360 (self-hosted Hunyuan PBR maps → fill layers): this
# one imports a textured GLB, so it must not share the lookdev queue.
FEATURE_PBR_GEN = "pbr_generation"
FEATURE_SCENE_GEN = "scene_gen"
FEATURE_MESH_SEGMENT = "mesh_segment"
# Tripo segmentation. Separate queues from FEATURE_MESH_SEGMENT (Jasper) so a
# Tripo job and a Jasper job on the same mesh don't collide on queue dedup,
# which keys on the job label.
FEATURE_TRIPO_SEGMENT = "tripo_segment"
FEATURE_SMART_SEGMENT = "smart_segment"
# Tripo Smart UV (/v3/mesh/uv) — re-unwrap a mesh's UVs.
FEATURE_TRIPO_UV = "tripo_uv"
FEATURE_SCENE_RECON = "scene_recon"
FEATURE_MATGEN = "matgen"
FEATURE_BRUSH_GEN = "brush_gen"
# Layer-mask generation: also a brush_gen backend job (purpose="layer_mask"),
# but its own client queue so it never locks the brush panel and vice versa.
FEATURE_LAYER_MASK_GEN = "layer_mask_gen"
FEATURE_LOOKDEV = "lookdev"
FEATURE_SCENE_GEN_EXP_LABELS = "scene_gen_exp_labels"
FEATURE_WORLD_LABS = "world_labs"

# ============================================================================
# RESULT DOWNLOAD
# ============================================================================

# Per-read socket timeout for the result transfer. Kept because it still kills
# a fully dead socket in ~2 min, but it is NOT a bound on the transfer: any
# trickle of bytes resets it on every chunk, which is exactly how a job sat in
# "Downloading…" for 10+ minutes in production. Deliberately not
# api.constants.HUNYUAN_TIMEOUT — that budgets a submit upload, not a download.
DOWNLOAD_SOCKET_TIMEOUT_S = 120.0

# Hard ceiling on ONE result transfer, spanning every retry attempt.
#
# Sizing: the biggest mesh this client ever moves is 200 MB (hunyuan
# MAX_FILE_SIZE_TOPOLOGY) and a textured Hunyuan Pro GLB comes back in the tens
# of MB. 1800 s covers ~150 MB at 85 KB/s or ~30 MB at 17 KB/s (an 18.9 MB GLB
# died at 10.3 MB on a ~17 KB/s line under the old 600 s, mixar-backend#2055).
# Slower than that floor is a stall, not a slow connection, and the user is
# better served by a failure they can retry than by an unbounded spinner
# holding a concurrency slot. It also bounds a job's whole worst case at
# ~90 min, since MAX_POLL_DURATION (3600 s) is the other half.
DOWNLOAD_TOTAL_DEADLINE_S = 1800.0

# Retry budget for one transfer. Connection resets, read timeouts, 5xx/408/429
# and truncated bodies are retried; a 4xx is not (a presigned S3 URL that 403s
# will keep 403ing, and re-deriving it client-side is not an option).
# Backoff is 2 s then 4 s, so retries add at most ~6 s of sleep. The retry loop
# SHARES DOWNLOAD_TOTAL_DEADLINE_S rather than extending it, so retrying can
# never push a transfer past the ceiling or outlive the presigned URL.
DOWNLOAD_MAX_ATTEMPTS = 3
DOWNLOAD_RETRY_BACKOFF_S = 2.0
DOWNLOAD_RETRY_BACKOFF_FACTOR = 2.0

# Read size. Every chunk boundary is also a cancel check and a deadline check,
# so this doubles as the granularity of both.
DOWNLOAD_CHUNK_BYTES = 8192

# Progress plumbing. The worker thread stamps byte counts onto the Job at most
# this often (plain attribute writes — never bpy, never _notify); a main-thread
# timer in FeatureQueue re-syncs the queue mirror every refresh interval and
# only when the byte count actually moved.
DOWNLOAD_PROGRESS_INTERVAL_S = 0.25
DOWNLOAD_PROGRESS_REFRESH_S = 0.5

# Main-thread watchdog for RUNNING_DOWNLOAD. Grace over the in-thread deadline
# so the worker's own error normally wins and this only fires when the thread
# died without registering either callback. Must exceed the 30 s watchdog tick
# granularity plus the retry backoff tail.
DOWNLOAD_WATCHDOG_DEADLINE_S = DOWNLOAD_TOTAL_DEADLINE_S + 120.0

# Queue-activity toast — one stable id, so every push replaces the previous
# item instead of stacking a toast per job.
QUEUE_TOAST_ID = "jobq_enqueued"

# The in-progress toast is STICKY (ttl <= 0 never expires). An auto-fading
# confirmation was the original problem: the agent enqueues a generation,
# reports back, and goes IDLE, leaving the user with nothing on screen to
# tell them work is still running or where to check it. The toast lives for
# as long as the queue has unfinished work and carries the "View Queue"
# action the whole time.
QUEUE_ACTIVE_TOAST_TTL_MS = 0

# Completion toast shown when a feature's jobs finish ("Image to 3D complete",
# "4 succeeded"). Transient — it reports a finished fact, and the results
# themselves are already in the scene.
QUEUE_READY_TOAST_TTL_MS = 10000

# Completion toasts are keyed per feature (catalog capability label) under
# this prefix, so a second Image to 3D batch replaces the first one's toast
# while an Auto Rig completion shown beside it is left alone.
QUEUE_DONE_TOAST_ID_PREFIX = "jobq_done:"

# Backwards-compatible alias — the id string is unchanged.
ENQUEUE_TOAST_ID = QUEUE_TOAST_ID

# Logging prefix
LOG_PREFIX = "[JobQueue]"

__all__ = (
    "MAX_POLL_DURATION",
    "MAX_CONSECUTIVE_POLL_ERRORS",
    "AUTH_RETRY_INTERVAL_S",
    "DOWNLOAD_SOCKET_TIMEOUT_S",
    "DOWNLOAD_TOTAL_DEADLINE_S",
    "DOWNLOAD_MAX_ATTEMPTS",
    "DOWNLOAD_RETRY_BACKOFF_S",
    "DOWNLOAD_RETRY_BACKOFF_FACTOR",
    "DOWNLOAD_CHUNK_BYTES",
    "DOWNLOAD_PROGRESS_INTERVAL_S",
    "DOWNLOAD_PROGRESS_REFRESH_S",
    "DOWNLOAD_WATCHDOG_DEADLINE_S",
    "FEATURE_IMAGE_TO_3D_PRO",
    "FEATURE_RETOPOLOGY",
    "FEATURE_SCENE_GEN_HP",
    "FEATURE_SCENE_GEN_LP",
    "FEATURE_HUNYUAN_RAPID",
    "FEATURE_HUNYUAN_PART",
    "FEATURE_HUNYUAN_UV",
    "FEATURE_TRIPO_UV",
    "FEATURE_MODEL_3D",
    "FEATURE_IMAGEGEN",
    "FEATURE_VIDEO_GEN",
    "FEATURE_VIDEO_UPSCALE",
    "FEATURE_IMAGE_UPSCALE",
    "FEATURE_LOOKDEV360",
    "FEATURE_PBR_GEN",
    "FEATURE_SCENE_GEN",
    "FEATURE_MESH_SEGMENT",
    "FEATURE_SCENE_RECON",
    "FEATURE_MATGEN",
    "FEATURE_BRUSH_GEN",
    "FEATURE_LAYER_MASK_GEN",
    "FEATURE_LOOKDEV",
    "FEATURE_SCENE_GEN_EXP_LABELS",
    "FEATURE_WORLD_LABS",
    "QUEUE_TOAST_ID",
    "QUEUE_ACTIVE_TOAST_TTL_MS",
    "QUEUE_READY_TOAST_TTL_MS",
    "QUEUE_DONE_TOAST_ID_PREFIX",
    "ENQUEUE_TOAST_ID",
    "LOG_PREFIX",
)
