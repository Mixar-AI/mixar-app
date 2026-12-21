# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The shipped startup file carries no account data.

The startup file is saved from a running, signed-in app, so the scene's
chat properties can capture whoever saved it. Every install ships that file.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STARTUP = Path(__file__).resolve().parents[1] / "src/release/datafiles/startup.mixar"
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[a-z]{2,}")
HOME = re.compile(rb"/Users/[A-Za-z0-9._-]+|[A-Z]:\\Users\\[A-Za-z0-9._ -]+|/home/[a-z][A-Za-z0-9._-]+")


def _blend_bytes():
    raw = STARTUP.read_bytes()
    if raw[:4] != b"\x28\xb5\x2f\xfd":
        return raw
    try:
        import zstandard
    except ImportError:
        if not shutil.which("zstd"):
            pytest.skip("needs the zstandard module or the zstd tool")
        return subprocess.run(["zstd", "-dc", str(STARTUP)], check=True,
                              capture_output=True).stdout
    return zstandard.ZstdDecompressor().decompressobj().decompress(raw)


def test_startup_file_has_no_email_address():
    assert not EMAIL.search(_blend_bytes()), (
        "startup.mixar holds an email address: clear the scene's "
        "mixie_chat_user_id (sign out) before saving the startup file")


def test_startup_file_has_no_home_directory_path():
    assert not HOME.search(_blend_bytes())
