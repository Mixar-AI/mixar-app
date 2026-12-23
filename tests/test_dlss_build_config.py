# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""DLSS ships with CUDA: the build configuration turns it on or stops.

Upstream defaults WITH_DLSS to OFF, and Cycles only prints a status line when the SDK headers
are missing, so Mixar shipped without DLSS and nothing said so. Runs the real preload script
offline on a copy whose pinned checksums match stand-in headers."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = (ROOT / "cmake/dlss_sdk.cmake").read_text(encoding="utf-8")
HEADERS = re.findall(r'"(nvsdk_ngx\w*\.h)=([0-9a-f]{64})"', MODULE)
CMAKE = shutil.which("cmake")
needs_cmake = pytest.mark.skipif(CMAKE is None, reason="Requires CMake")


def configure(tmp_path, *, cached=True, apple=False, env=()):
    shutil.copytree(ROOT / "cmake", tmp_path / "cmake")
    version = re.search(r"set\(MIXAR_DLSS_VERSION (\S+)\)", MODULE)[1]
    include = tmp_path / "build/_deps" / f"dlss-{version}"
    include.mkdir(parents=True)
    text = MODULE
    for name, checksum in HEADERS:
        text = text.replace(checksum, hashlib.sha256(name.encode()).hexdigest())
        if cached:
            (include / name).write_bytes(name.encode())
    (tmp_path / "cmake/dlss_sdk.cmake").write_text(text, encoding="utf-8")
    script = tmp_path / "run.cmake"
    script.write_text(
        f"set(CMAKE_HOST_APPLE {'ON' if apple else 'OFF'})\n"
        f'include("{(tmp_path / "cmake/mixar_overrides.cmake").as_posix()}")\n'
        'message(STATUS "RESULT dlss=${WITH_DLSS} include=${DLSS_INCLUDE_DIR}")\n',
        encoding="utf-8")
    # Every download goes to a closed port.
    closed = dict.fromkeys(("https_proxy", "HTTPS_PROXY", "all_proxy"), "http://127.0.0.1:9")
    run_env = {k: v for k, v in os.environ.items() if not k.startswith("MIXAR_")}
    done = subprocess.run([CMAKE, "-P", str(script)], env={**run_env, **closed, **dict(env)},
                          capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr, include


@needs_cmake
def test_dlss_is_on_by_default_with_verified_headers(tmp_path):
    code, output, include = configure(tmp_path)
    assert code == 0, output
    assert f"RESULT dlss=ON include={include.resolve().as_posix()}" in output


@needs_cmake
@pytest.mark.parametrize("options", [
    {"env": {"MIXAR_DLSS": "0"}}, {"env": {"MIXAR_CUDA": "0"}}, {"apple": True},
])
def test_dlss_is_off_without_needing_headers(tmp_path, options):
    code, output, _ = configure(tmp_path, cached=False, **options)
    assert code == 0, output
    assert "RESULT dlss=OFF" in output


@needs_cmake
def test_missing_headers_stop_the_configure(tmp_path):
    code, output, include = configure(tmp_path, cached=False)
    assert code != 0
    assert "MIXAR_DLSS=0" in output
    assert not list(include.iterdir())


def test_windows_build_without_cuda_also_drops_dlss():
    build = (ROOT / "scripts/windows/build.bat").read_text(encoding="utf-8")
    lines = [line for line in build.splitlines() if "-DWITH_CYCLES_DEVICE_CUDA=OFF" in line]
    assert len(lines) == 2
    assert all("-DWITH_DLSS=OFF" in line for line in lines)


def test_releases_refuse_a_build_without_dlss():
    workflow = ROOT / ".github/workflows/release.yml"
    if not workflow.exists():
        pytest.skip("The release workflow is not published")
    text = workflow.read_text(encoding="utf-8")
    assert 'findstr /X /C:"WITH_DLSS:BOOL=ON"' in text
    assert "grep -q '^WITH_DLSS:BOOL=ON$'" in text


def test_sdk_version_matches_the_pinned_blender():
    pinned = ROOT / "upstream/build_files/buildbot/config/blender_version.cmake"
    if not pinned.exists():
        pytest.skip("Requires the upstream submodule")
    upstream = re.search(r"set\(DLSS_VERSION\s+(\S+)\)", pinned.read_text(encoding="utf-8"))[1]
    assert f"set(MIXAR_DLSS_VERSION {upstream})" in MODULE
