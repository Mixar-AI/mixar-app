# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Compile the real weakref registry into a test-only Python extension."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.parametrize("free_threaded", [False, True])
def test_native_weakref_registry(tmp_path, free_threaded):
    root = Path(__file__).resolve().parents[6]
    python = (os.environ.get("MIXAR_TEST_FREE_THREADED_PYTHON") if free_threaded
              else os.environ.get("MIXAR_TEST_PYTHON", sys.executable))
    if not python:
        pytest.skip("Set MIXAR_TEST_FREE_THREADED_PYTHON to exercise the no-GIL ABI")
    if sys.platform == "win32":
        pytest.skip("Windows extension compiler/linker adapter is not implemented yet")
    probe = subprocess.run(
        [python, "-I", "-c", "import json,sysconfig; print(json.dumps({"
         "'include':sysconfig.get_path('include'),"
         "'suffix':sysconfig.get_config_var('EXT_SUFFIX'),"
         "'free':sysconfig.get_config_var('Py_GIL_DISABLED') == 1}))"],
        capture_output=True, text=True, check=True, timeout=20,
    )
    runtime = json.loads(probe.stdout)
    if not free_threaded and os.environ.get("MIXAR_TEST_PYTHON_INCLUDE"):
        runtime["include"] = os.environ["MIXAR_TEST_PYTHON_INCLUDE"]
    if free_threaded:
        assert runtime["free"], "Selected test interpreter does not have the free-threaded ABI"
    if sys.platform == "darwin":
        if not shutil.which("xcrun"):
            pytest.skip("Native test requires Xcode command-line tools")
        sdk = subprocess.run(
            ["xcrun", "--sdk", "macosx", "--show-sdk-path"],
            capture_output=True, text=True, check=True, timeout=15,
        ).stdout.strip()
        compiler = ["xcrun", "--sdk", "macosx", "clang++", "-isysroot", sdk,
                    "-undefined", "dynamic_lookup"]
    else:
        executable = shutil.which("clang++") or shutil.which("g++")
        if not executable:
            pytest.skip("Native test requires clang++ or g++")
        compiler = [executable]
    native = root / "src/source/blender/python/generic"
    module = tmp_path / ("mixar_weakref_test" + runtime["suffix"])
    flags = []
    environment = dict(os.environ)
    sanitizer = os.environ.get("MIXAR_TEST_SANITIZER")
    if sanitizer:
        assert sanitizer in {"address,undefined", "thread"}
        if sys.platform != "darwin":
            pytest.skip("Extension sanitizer preload adapter currently requires macOS")
        resource = subprocess.run(
            ["xcrun", "clang++", "--print-resource-dir"],
            capture_output=True, text=True, check=True, timeout=15,
        ).stdout.strip()
        kind = "tsan" if sanitizer == "thread" else "asan"
        environment["DYLD_INSERT_LIBRARIES"] = str(
            Path(resource) / "lib/darwin" / f"libclang_rt.{kind}_osx_dynamic.dylib")
        flags = ["-O1", "-g", "-fno-omit-frame-pointer", "-fsanitize=" + sanitizer]
    compiled = subprocess.run(
        compiler + ["-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-shared"] + flags + [
                    "-fPIC", "-pthread", "-I", runtime["include"], "-I", str(native),
                    str(native / "tests/mixar_weakref_test_module.cc"), "-o", str(module)],
        capture_output=True, text=True, timeout=60,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    script = Path(__file__).with_name("parallel_weakref_probe.py")
    command = [python, "-I", str(script), str(tmp_path)]
    if free_threaded:
        command.append("--require-no-gil")
    run = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=90)
    assert run.returncode == 0, run.stdout + run.stderr
    assert not run.stderr, run.stderr  # Includes unraisable weakref callback errors.
    result = json.loads(run.stdout)
    assert result["status"] == "passed" and len(result["threads"]) == 10
    if free_threaded:
        assert result["gil_enabled"] is False
