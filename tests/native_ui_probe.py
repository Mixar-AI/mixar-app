# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compile standalone C++17 UI probes with the host compiler in a test directory."""

from functools import lru_cache
import os
from pathlib import Path
import shutil
import subprocess


@lru_cache(maxsize=1)
def _msvc_paths():
    """Query the installed x64 toolchain once, without changing pytest's environment."""
    if shutil.which("cl.exe") and os.environ.get("INCLUDE") and os.environ.get("LIB"):
        return {}

    installer = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    vswhere = installer / "Microsoft Visual Studio/Installer/vswhere.exe"
    if not vswhere.exists():
        return {}
    script = subprocess.check_output([
        str(vswhere), "-latest", "-products", "*", "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-find",
        r"VC\Auxiliary\Build\vcvars64.bat", "-utf8",
    ], encoding="utf-8-sig").strip()
    if not script:
        return {}

    # Only the compiler's search paths belong in the child process.
    paths = subprocess.check_output([
        os.environ["COMSPEC"], "/d", "/u", "/c", "call", script, ">nul",
        "&&", "set", "INCLUDE", "&&", "set", "LIB", "&&", "set", "PATH",
    ], encoding="utf-16-le")
    result = {}
    for line in paths.splitlines():
        key, _, value = line.partition("=")
        if key.upper() in {"INCLUDE", "LIB", "LIBPATH", "PATH"}:
            result[key.upper()] = value
    return result


def compile_ui_probe(binary, sources, includes, *, strict=False, flags=(), required=True):
    """Build in the probe directory so no compiler outputs reach the checkout."""
    binary = binary.resolve()
    if os.name == "nt":
        binary = binary.with_suffix(".exe")
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    env = None
    if compiler:
        options = ["-std=c++17", "-O0", "-o", str(binary)]
        if strict:
            options += ["-Wall", "-Werror"]
    elif os.name == "nt":
        env = {**os.environ, **_msvc_paths()}
        compiler = shutil.which("cl.exe", path=env["PATH"])
        options = ["/nologo", "/std:c++17", "/EHsc", "/utf-8", "/Od", f"/Fe{binary}"]
        if strict:
            options += ["/W3", "/WX"]
    if not compiler:
        if not required:
            import pytest
            pytest.skip("C++17 compiler unavailable")
        raise RuntimeError("Install a C++17 compiler to run the native UI tests")

    subprocess.run([
        compiler, *options, *flags, *(f"-I{path}" for path in includes),
        *(str(source) for source in sources),
    ], cwd=binary.parent, env=env, check=True)
    return binary
