# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The shipped .blend data files carry no account data.

The startup file is saved from a running, signed-in app, so the scene's
chat properties can capture whoever saved it, and any saved .blend records
the paths of the machine it was saved on. Every install ships these files.
"""
import io
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "src/release/datafiles/startup.mixar",
    "src/scripts/mixar/modules/paint/core/lib/lib.blend",
)
# A cleaned path keeps its length: the account name becomes a run of "u".
HOME_NAME = re.compile(rb"(?:/Users/|[A-Z]:\\Users\\|/home/)([A-Za-z0-9._ -]+)")
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[a-z]{2,}")


def _blend_bytes(rel):
    path = ROOT / rel
    raw = path.read_bytes()
    if raw[:4] != b"\x28\xb5\x2f\xfd":
        return raw
    try:
        import zstandard
    except ImportError:
        if not shutil.which("zstd"):
            pytest.skip("needs the zstandard module or the zstd tool")
        return subprocess.run(["zstd", "-dc", str(path)], check=True,
                              capture_output=True).stdout
    # Blender writes several frames; read them all, not just the first.
    return zstandard.ZstdDecompressor().stream_reader(
        io.BytesIO(raw), read_across_frames=True).read()


@pytest.mark.parametrize("rel", FILES)
def test_file_decompresses_to_a_whole_blend(rel):
    data = _blend_bytes(rel)
    assert data[:7] == b"BLENDER" and b"ENDB" in data[-64:], rel


@pytest.mark.parametrize("rel", FILES)
def test_file_has_no_email_address(rel):
    assert not EMAIL.search(_blend_bytes(rel)), (
        f"{rel} holds an email address: for the startup file, clear the "
        "scene's mixie_chat_user_id (sign out) before saving it")


@pytest.mark.parametrize("rel", FILES)
def test_file_has_no_home_directory_name(rel):
    names = {m.group(1) for m in HOME_NAME.finditer(_blend_bytes(rel))}
    assert all(set(n) == {ord("u")} for n in names), (
        f"{rel} holds a home-directory path with an account name")
