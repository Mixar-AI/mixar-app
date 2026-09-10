# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Compile and exercise the native coordinator; no bpy mock can satisfy this test."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.parametrize("sources", [
    ("mixar_task_access_test.cc", "mixar_task_access_lifecycle_test.cc",
     "mixar_task_access_concurrency_test.cc"),
    ("mixar_lifetime_access_test.cc",),
    ("mixar_native_access_test.cc",),
    ("mixar_parallel_diagnostic_test.cc",),
    ("mixar_native_wait_test.cc",),
    ("mixar_task_changes_test.cc",),
    ("mixar_node_lifetime_test.cc",),
    ("mixar_node_bindings_test.cc",),
    ("mixar_batch_admission_test.cc",),
])
def test_native_access_coordinator(tmp_path, sources):
    root = Path(__file__).resolve().parents[6]
    native = root / "src/source/blender/blenlib"
    if sys.platform == "darwin":
        if not shutil.which("xcrun"):
            pytest.skip("Native coordinator test requires Xcode command-line tools")
        sdk = subprocess.run(
            ["xcrun", "--sdk", "macosx", "--show-sdk-path"],
            capture_output=True, text=True, check=True, timeout=15,
        ).stdout.strip()
        compiler = ["xcrun", "--sdk", "macosx", "clang++", "-isysroot", sdk]
    else:
        executable = shutil.which("clang++") or shutil.which("g++")
        if not executable:
            pytest.skip("Native coordinator test requires clang++ or g++")
        compiler = [executable]
    output = tmp_path / ("native-access.exe" if sys.platform == "win32" else "native-access")
    command = compiler + ["-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror"]
    if sys.platform != "win32":
        command.append("-pthread")
    command += ["-I", str(native)]
    command += [str(native / "tests" / name) for name in sources]
    command += ["-o", str(output)]
    compiled = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    result = subprocess.run([str(output)], capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
