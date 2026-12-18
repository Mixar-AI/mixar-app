# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the native extractor using an existing Blender build's headers and flags."""
import json
from pathlib import Path
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXTRACTOR = Path("source/blender/draw/intern/mesh_extractors/extract_mesh_ibo_lines_adjacency.cc")


def test_mesh_adjacency(tmp_path):
    database = ROOT / "build/Dev/compile_commands.json"
    if sys.platform != "linux" or not database.exists():
        raise unittest.SkipTest("requires the Linux Dev Blender compile database")
    entry = next(item for item in json.loads(database.read_text())
                 if item["file"].endswith(str(EXTRACTOR)))
    command = shlex.split(entry["command"])
    flags = command[:command.index("-o")]
    extractor = ROOT / "src" / EXTRACTOR
    if not extractor.exists():
        extractor = ROOT / "upstream" / EXTRACTOR
    binary = tmp_path / "adjacency"
    subprocess.run([
        *flags, "-I", str(Path(entry["file"]).parent.parent),
        "-I", str(Path(entry["file"]).parent),
        str(ROOT / "tests/native/mesh_adjacency.cc"), str(extractor), "-o", str(binary),
    ], cwd=entry["directory"], check=True)
    subprocess.run([binary], check=True)
