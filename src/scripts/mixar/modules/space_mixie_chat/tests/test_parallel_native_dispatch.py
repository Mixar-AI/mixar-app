# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exercise the actual C++ dispatcher with a test host, separately from bpy/app proof."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.parametrize("subject", ["dispatch", "output"])
def test_native_python_transports(tmp_path, subject):
    python = os.environ.get("MIXAR_TEST_FREE_THREADED_PYTHON")
    if not python:
        pytest.skip("Set MIXAR_TEST_FREE_THREADED_PYTHON to test dispatcher transport")
    if sys.platform == "win32":
        pytest.skip("Windows native extension adapter is not implemented")
    root = Path(__file__).resolve().parents[6]
    runtime = json.loads(subprocess.check_output([
        python, "-I", "-c", "import json,sysconfig; print(json.dumps({"
        "'include':sysconfig.get_path('include'),'suffix':sysconfig.get_config_var('EXT_SUFFIX'),"
        "'free':sysconfig.get_config_var('Py_GIL_DISABLED')}))"], text=True, timeout=20))
    assert runtime["free"] == 1
    flags = []
    environment = dict(os.environ)
    if sys.platform == "darwin":
        sdk = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-path"],
                                      text=True, timeout=15).strip()
        compiler = ["xcrun", "--sdk", "macosx", "clang++", "-isysroot", sdk,
                    "-undefined", "dynamic_lookup"]
    else:
        compiler = [shutil.which("clang++") or shutil.which("g++")]
        if not compiler[0]:
            pytest.skip("A C++ compiler is required")
    sanitizer = os.environ.get("MIXAR_TEST_SANITIZER")
    if sanitizer:
        assert sanitizer in {"address,undefined", "thread"}
        if sys.platform != "darwin":
            pytest.skip("Sanitizer preload adapter requires macOS")
        resource = subprocess.check_output(["xcrun", "clang++", "--print-resource-dir"],
                                          text=True, timeout=15).strip()
        kind = "tsan" if sanitizer == "thread" else "asan"
        environment["DYLD_INSERT_LIBRARIES"] = str(
            Path(resource) / "lib/darwin" / f"libclang_rt.{kind}_osx_dynamic.dylib")
        flags = ["-O1", "-g", "-fno-omit-frame-pointer", "-fsanitize=" + sanitizer]
    native = root / "src/source/blender/python/intern"
    includes = [runtime["include"], str(root / "src/source/blender/blenlib"),
                str(root / "upstream/source/blender/blenlib"),
                str(root / "src/source/blender/blenkernel"), str(native)]
    command = compiler + ["-std=c++17", "-DNDEBUG", "-O2", "-Wall", "-Wextra",
                          "-Werror", "-shared", "-fPIC", "-pthread"] + flags
    for include in includes:
        command += ["-I", include]
    sources = (["bpy_task_main_dispatch.cc", "bpy_task_main_access.cc",
                "bpy_task_main_frame.cc", "tests/mixar_task_main_frame_probe.cc",
                "tests/mixar_task_main_dispatch_probe.cc",
                "tests/mixar_main_dispatch_test_module.cc"] if subject == "dispatch" else
               ["bpy_task_output.cc", "tests/mixar_output_test_module.cc"])
    module = "mixar_" + subject + "_test"
    command += [str(native / source) for source in sources]
    command += ["-o", str(tmp_path / (module + runtime["suffix"]))]
    compiled = subprocess.run(command, capture_output=True, text=True, timeout=90)
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    program = ("import sys; sys.path.insert(0, sys.argv[1]); import mixar_dispatch_test; "
               "assert not sys._is_gil_enabled(); "
               "assert all(mixar_dispatch_test.run() for _ in range(10)); "
               "assert not sys._is_gil_enabled(); print('DISPATCH_TRANSPORT_PASSED')")
    if subject == "output":
        program = OUTPUT_PROGRAM
    run = subprocess.run([python, "-I", "-c", program, str(tmp_path)], env=environment,
                         capture_output=True, text=True, timeout=45)
    assert run.returncode == 0, run.stdout + run.stderr
    assert not run.stderr, run.stderr
    assert subject.upper() + "_TRANSPORT_PASSED" in run.stdout


OUTPUT_PROGRAM = r'''
import gc, sys, threading
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, sys.argv[1])
import mixar_output_test as native
assert not sys._is_gil_enabled()
printer, handle = native.make(1024 * 1024)
barrier = threading.Barrier(10, timeout=10)
def writer(index):
    barrier.wait()
    for row in range(100):
        printer(index, row, sep=':')
with ThreadPoolExecutor(max_workers=10) as pool:
    list(pool.map(writer, range(10)))
lines = native.read(handle).splitlines()
assert len(lines) == 1000
assert set(lines) == {f'{i}:{j}' for i in range(10) for j in range(100)}
native.close(handle)
del handle
gc.collect()
try:
    printer('late')
except RuntimeError:
    pass
else:
    raise AssertionError('Closed output accepted a write')
printer, handle = native.make(4)
printer('é', end='')
printer('é', end='')
assert native.read(handle) == 'éé'
try:
    printer('x', end='')
except BufferError:
    pass
else:
    raise AssertionError('Output exceeded its byte cap')
assert native.read(handle) == 'éé'
for options in ({'file': object()}, {'sep': 3}, {'unknown': True}, {'flush': object()}):
    try:
        printer('invalid', **options)
    except TypeError:
        pass
    else:
        raise AssertionError('Invalid print option accepted')
native.close(handle)
assert not sys._is_gil_enabled()
print('OUTPUT_TRANSPORT_PASSED')
'''
