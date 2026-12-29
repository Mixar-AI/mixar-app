# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the real range dispatcher, slab join, disk fixups and both oracles.

The fake callback emits a deliberately unaligned pointer array with elements
requested before the header, shared forward references and colliding hints.
"""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

BLO = Path(__file__).parents[2] / "src/source/blender/blenloader/intern"


def test_parallel_stream_matches_serial_and_skips_main_callbacks(tmp_path):
    compiler = shutil.which("c++")
    if sys.platform == "win32" or not compiler:
        pytest.skip("requires standalone c++")
    binary = tmp_path / "parallel"
    subprocess.run([compiler, "-std=c++20", "-pthread", str(Path(__file__).with_name(
        "snapshot_parallel.cc")), "-I", str(BLO), "-o", str(binary)], check=True)
    result = subprocess.run([str(binary)], check=True, capture_output=True, text=True)
    assert result.stderr.count("mismatches=0") == 2
    assert result.stderr.count("encoded=4096 off_main=4096") == 2
    assert result.stderr.count("mismatches=1") == 1  # injected worker corruption
