# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check operator return and callback boundaries in the actual app."""
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("size", ["--small", "--large"])
@pytest.mark.parametrize("path", ["--in-place", "--reader"])
@pytest.mark.parametrize("windowed", [False, True])
def test_operator_matrices(tmp_path, size, path, windowed):
    binary = Path(os.getenv("MIXAR_APP", ROOT / "build/Dev/bin/Mixar.app"))
    if binary.suffix == ".app":
        binary = binary / "Contents/MacOS/Mixar"
    if not binary.is_file():
        pytest.skip("requires a Mixar binary")
    if windowed and os.getenv("MIXAR_QA_WINDOWED") != "1":
        pytest.skip("enable MIXAR_QA_WINDOWED=1 with an available desktop")
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path), BLENDER_USER_RESOURCES=str(tmp_path),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"))
    command = [str(binary), *([] if windowed else ["-b"]), "--factory-startup",
               "--disable-autoexec", "--offline-mode", "--python-exit-code", "1",
               "-P", str(ROOT / "tests/qa/undo_evaluation_e2e.py"), "--", size, path]
    result = subprocess.run(command, env=env, timeout=120, capture_output=True, text=True)
    assert result.returncode == 0 and "EVALUATION_OK" in result.stdout, (
        result.stdout[-2000:], result.stderr[-2000:])
