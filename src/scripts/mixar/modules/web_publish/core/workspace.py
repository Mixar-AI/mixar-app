# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Temporary publish workspace (GLB + thumbnail). No bpy: the worker thread
owns cleanup. It lives in the render worker's session folder, which is removed
at quit and, after a crash, by the next launch."""

from __future__ import annotations

import os
import shutil
import tempfile
from typing import Tuple

from mixar.modules.web_publish.constants import (
    GLB_EXPORT_FILENAME,
    THUMBNAIL_FILENAME,
    WORKSPACE_PREFIX,
)


def make_export_workspace() -> Tuple[str, str]:
    """``(workspace, glb_path)`` in a fresh temp directory. Caller cleans up."""
    from mixar.modules.common.render_worker import supervisor

    workspace = tempfile.mkdtemp(prefix=WORKSPACE_PREFIX, dir=supervisor.root_dir())
    return workspace, os.path.join(workspace, GLB_EXPORT_FILENAME)


def thumbnail_path(workspace: str) -> str:
    return os.path.join(workspace, THUMBNAIL_FILENAME)


def cleanup_workspace(workspace: str) -> None:
    """Remove a workspace made by ``make_export_workspace`` (best-effort)."""
    if not workspace or not os.path.basename(workspace).startswith(WORKSPACE_PREFIX):
        return
    shutil.rmtree(workspace, ignore_errors=True)
