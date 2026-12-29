# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exercise the native reader against the Linux x64 Dev build after make build."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_zstd_reader(tmp_path):
    root = Path(__file__).resolve().parents[2]
    libs = root / "build/Dev/lib"
    deps = root / "upstream/lib/linux_x64"
    compiler = shutil.which("c++")
    if not compiler or not (libs / "libbf_blenlib.a").exists() or not (deps / "tbb/lib/libtbb.so").exists():
        pytest.skip("needs a Linux x64 Dev build and its bundled libraries")
    binary = tmp_path / "zstd_reader_test"
    subprocess.run([
        compiler, "-std=c++20", f"-I{root}/upstream/source/blender/blenlib",
        f"-I{deps}/zstd/include", Path(__file__).with_name("zstd_reader_test.cc"),
        f"-L{libs}", "-lbf_blenlib", "-lbf_intern_guardedalloc", deps / "zstd/lib/libzstd.a",
        "-lextern_wcwidth", deps / "zlib/lib/libz.a", f"-L{deps}/tbb/lib", "-ltbb",
        f"-Wl,-rpath,{deps}/tbb/lib", "-o", binary,
    ], check=True)
    subprocess.run([binary], check=True)
