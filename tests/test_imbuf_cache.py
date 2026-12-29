# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with python3 tests/test_imbuf_cache.py after a Linux Dev build."""

import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build/Dev"
DATABASE = BUILD / "compile_commands.json"


@unittest.skipUnless(sys.platform == "linux" and DATABASE.exists(), "needs Linux Dev libraries")
class CacheTest(unittest.TestCase):
    def test_cross_cache_eviction(self):
        source = "source/blender/imbuf/intern/cache.cc"
        entry = next(row for row in json.loads(DATABASE.read_text())
                     if row["file"].endswith("/" + source))
        flags = shlex.split(entry["command"].split(" -o ")[0])
        with tempfile.TemporaryDirectory(dir=BUILD) as directory:
            exe = Path(directory) / "cache_test"
            subprocess.run([
                *flags, ROOT / "tests/native/imbuf_cache.cc", ROOT / "src" / source,
                "-o", exe, "-Wl,--gc-sections", "-ffunction-sections", "-Llib",
                "-lbf_intern_memutil", "-lbf_blenlib", "-lbf_intern_guardedalloc", "-pthread",
            ], cwd=BUILD, check=True)
            subprocess.run([exe], cwd=directory, check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
