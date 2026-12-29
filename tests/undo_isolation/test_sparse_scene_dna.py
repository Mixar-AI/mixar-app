# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Link the production oracle to existing Blender DNA archives without running Blender."""

from pathlib import Path
import platform
import shutil
import subprocess

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def test_real_scene_dna(tmp_path):
    if platform.system() != "Darwin" or platform.machine() != "arm64" or not shutil.which("c++"):
        pytest.skip("requires the native macOS arm64 archives and C++ compiler")

    roots = [ROOT]
    if (ROOT / ".git").is_file() and shutil.which("git"):
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"], cwd=ROOT, text=True).strip()
        roots.append((ROOT / common).resolve().parent)
    upstream = next((r / "upstream" for r in roots if (r / "upstream/source/blender").is_dir()), None)
    archives = next((d for r in roots for d in (r / "build/Dev/lib", r / "build/Prod/lib")
                     if (d / "libbf_dna.a").exists()), None)
    if not upstream or not archives or not (upstream / "lib/macos_arm64/fmt/lib/libfmt.a").exists():
        pytest.skip("requires upstream headers, dependencies and prebuilt DNA library")

    lib = upstream / "lib/macos_arm64"
    overlay = ROOT / "src/source/blender"
    includes = [overlay / "depsgraph/intern/eval", overlay / "makesdna",
                upstream / "source/blender/makesdna", upstream / "source/blender/blenlib",
                upstream / "intern/guardedalloc", upstream / "intern/atomic", upstream / "intern/clog",
                lib / "fmt/include", lib / "tbb/include"]
    binary = tmp_path / "scene_dna"
    subprocess.run([
        "c++", "-std=c++20", "-DNDEBUG", "-funsigned-char",
        *(f"-I{path}" for path in includes), HERE / "sparse_scene_dna.cc",
        "-Wl,-dead_strip", f"-L{archives}", "-lbf_dna", "-lbf_dna_blenlib", "-lbf_blenlib",
        "-lbf_intern_guardedalloc", "-lbf_intern_clog", "-lextern_xxhash",
        lib / "fmt/lib/libfmt.a", lib / "tbb/lib/libtbb.dylib", f"-Wl,-rpath,{lib}/tbb/lib",
        # The prebuilt macOS Blender archives use libc++ even with a GCC fixture.
        "-framework", "CoreFoundation", "-lc++", "-o", binary,
    ], check=True)
    result = subprocess.run([binary], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stderr.count("stage=scene result=mismatch") == 16, result.stderr
    assert "struct=CollectionObject member=sort_index" in result.stderr
    assert "struct=Strip member=input1" in result.stderr
    assert "struct=IDPropertyData member=val" in result.stderr
    assert "struct=Base member=flag" in result.stderr
    invalid = [line for line in result.stderr.splitlines() if "result=invalid" in line]
    assert len(invalid) == 5, result.stderr
    for line, expected in zip(invalid, (
        "struct=Base member=prev rule=previous_link",
        "struct=ViewLayer member=object_bases.last rule=tail_link",
        "struct=ViewLayer member=basact rule=active_in_list",
        "struct=UnknownType member=- rule=alias_lookup",
        "struct=Scene member=- rule=struct_size",
    )):
        assert expected in line
