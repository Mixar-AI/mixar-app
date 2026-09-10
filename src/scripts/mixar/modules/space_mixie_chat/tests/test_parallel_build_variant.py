# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exercise build admission/isolation without configuring a full Blender tree."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[6]


@pytest.fixture
def build_fixture(tmp_path):
    scripts = tmp_path / "scripts/unix"
    scripts.mkdir(parents=True)
    for name in ("settings.sh", "build.sh"):
        shutil.copy2(ROOT / "scripts/unix" / name, scripts / name)
    (tmp_path / "VERSION").write_text("0.0.0\n")
    (tmp_path / ".env").write_text("MIXAR_ENV=Dev\n")
    environment = dict(os.environ)
    environment.pop("MIXAR_BUILD_VARIANT", None)
    environment.pop("MIXAR_PARALLEL_PYTHON", None)
    environment.pop("MIXAR_PARALLEL_BUILD_SLOT", None)
    # These path/admission tests need no real CPU inventory or platform probe.
    # Keep macOS sandbox restrictions out of the fixture's unrelated setup.
    binaries = tmp_path / "fixture-bin"
    binaries.mkdir()
    sysctl = binaries / "sysctl"
    sysctl.write_text('#!/bin/sh\n[ "$*" = "-n hw.ncpu" ] || exit 1\nprintf "4\\n"\n')
    sysctl.chmod(0o755)
    environment["PATH"] = str(binaries) + os.pathsep + environment.get("PATH", "")
    return tmp_path, scripts, environment


def _settings(fixture, variant):
    root, scripts, environment = fixture
    if variant is not None:
        environment["MIXAR_BUILD_VARIANT"] = variant
    return subprocess.run(
        ["bash", "-c", 'set -eu; source "$1"; printf "%s\\n" "$SOURCE_DIR" "$BUILD_ENV_DIR"',
         "settings-test", str(scripts / "settings.sh")],
        cwd=root, env=environment, capture_output=True, text=True, timeout=20,
    )


@pytest.mark.parametrize("variant", [None, "default"])
def test_default_build_paths_are_preserved(build_fixture, variant):
    root, _, _ = build_fixture
    result = _settings(build_fixture, variant)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [str(root / "source"), str(root / "build/Dev")]


def test_parallel_build_paths_are_separate(build_fixture):
    root, _, _ = build_fixture
    result = _settings(build_fixture, "parallel-python")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        str(root / "build/parallel-python-source"), str(root / "build/Dev-parallel-python"),
    ]
    assert not (root / "source").exists()


@pytest.mark.parametrize("slot", ["development", "node-bindings", "a" * 48])
def test_named_parallel_slot_isolates_source_cache_and_app(build_fixture, slot):
    root, _, environment = build_fixture
    environment["MIXAR_PARALLEL_BUILD_SLOT"] = slot
    result = _settings(build_fixture, "parallel-python")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        str(root / f"build/parallel-python-source-{slot}"),
        str(root / f"build/Dev-parallel-python-{slot}"),
    ]
    assert not (root / "build/Dev-parallel-python").exists()


@pytest.mark.parametrize("slot", ["../Dev", "/tmp/out", "x/y", "-dev", "Dev", "x y", "a" * 49])
def test_named_slot_rejects_unsafe_or_ambiguous_paths(build_fixture, slot):
    root, _, environment = build_fixture
    environment["MIXAR_PARALLEL_BUILD_SLOT"] = slot
    result = _settings(build_fixture, "parallel-python")
    assert result.returncode != 0
    assert "MIXAR_PARALLEL_BUILD_SLOT requires" in result.stderr
    assert not (root / "build").exists()


def test_named_slot_cannot_silently_select_default_build(build_fixture):
    _, _, environment = build_fixture
    environment["MIXAR_PARALLEL_BUILD_SLOT"] = "development"
    result = _settings(build_fixture, "default")
    assert result.returncode != 0
    assert "MIXAR_PARALLEL_BUILD_SLOT requires" in result.stderr


@pytest.mark.parametrize("variant", ["../Dev", "/tmp/source", "parallel-python/../../source"])
def test_invalid_variant_cannot_select_an_arbitrary_cleanup_path(build_fixture, variant):
    root, _, _ = build_fixture
    result = _settings(build_fixture, variant)
    assert result.returncode != 0
    assert "Unsupported MIXAR_BUILD_VARIANT" in result.stderr
    assert not (root / "build").exists()


@pytest.mark.parametrize("arguments", [
    ["--target"], ["--target", "--configure-only"],
    ["--configure-only", "--target", "bf_python"], ["--unknown"],
    ["--target", "bf_python", "--target", "bf_python_bmesh"],
])
def test_invalid_build_arguments_fail_before_overlay(build_fixture, arguments):
    root, scripts, environment = build_fixture
    result = subprocess.run(
        ["bash", str(scripts / "build.sh"), *arguments], cwd=root, env=environment,
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 2
    assert "overlay.sh" not in result.stderr
    assert not (root / "source").exists()


def test_parallel_build_requires_an_executable_before_overlay(build_fixture):
    root, scripts, environment = build_fixture
    environment["MIXAR_BUILD_VARIANT"] = "parallel-python"
    environment["MIXAR_PARALLEL_PYTHON"] = str(root / "missing-python")
    result = subprocess.run(
        ["bash", str(scripts / "build.sh"), "--configure-only"],
        cwd=root, env=environment, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 2
    assert "free-threaded Python executable" in result.stderr
    assert not (root / "build/parallel-python-source").exists()


def test_cmake_rejects_a_regular_python_abi(tmp_path):
    if not shutil.which("cmake"):
        pytest.skip("CMake is needed for the runtime admission test")
    if getattr(sys, "_is_gil_enabled", lambda: True)() is False:
        pytest.skip("This rejection case requires a regular Python interpreter")
    environment = dict(os.environ, MIXAR_BUILD_VARIANT="parallel-python",
                       MIXAR_PARALLEL_PYTHON=sys.executable)
    result = subprocess.run(
        ["cmake", "-P", str(ROOT / "cmake/parallel_python.cmake")],
        cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0
    assert "free-threaded runtime" in result.stderr
    assert not (tmp_path / "python-runtime").exists()


@pytest.mark.parametrize("patch_name", sorted(
    path.name for path in (ROOT / "src/source/blender/mixar_patches").glob("*.patch")
))
def test_native_patch_applies_to_pinned_upstream_without_fuzz(tmp_path, patch_name):
    patch = shutil.which("patch")
    patch_file = ROOT / "src/source/blender/mixar_patches" / patch_name
    patches = sorted(path for path in patch_file.parent.glob("*.patch")
                     if path.name <= patch_name)
    relatives = sorted({line.removeprefix("--- a/") for path in patches
                        for line in path.read_text().splitlines()
                        if line.startswith("--- a/")})
    assert relatives
    originals = [ROOT / "upstream" / relative for relative in relatives]
    if not patch or not all(original.is_file() for original in originals):
        pytest.skip("Native patch test requires patch and the upstream checkout")
    before = [original.read_bytes() for original in originals]
    destinations = [tmp_path / relative for relative in relatives]
    for original, destination in zip(originals, destinations):
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, destination)
    for path in patches:
        result = subprocess.run(
            [patch, "-t", "-N", "-F", "0", "-p1", "-d", str(tmp_path), "-i", str(path)],
            capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    assert [original.read_bytes() for original in originals] == before
    updated = "\n".join(destination.read_text() for destination in destinations)
    if "startup-gate" in patch_name:
        assert updated.index("config.enable_gil = 1") < updated.index("Py_InitializeFromConfig(&config)")
    elif "refcount-accessors" in patch_name:
        assert "var->ob_refcnt" not in updated
        assert updated.count("int(Py_REFCNT(var))") == 2
    elif "owned-weakref" in patch_name:
        assert "static PyC_WeakRefRegistry id_weakref_pool" in updated
        assert "_id_tmp_ptr" not in updated
        assert "id_weakref_pool.close()" in updated
    elif "retirement-boundaries" in patch_name:
        assert updated.count("MixarTaskRetirementScope retirement;") == 8
    elif "native-lifetime-probe" in patch_name:
        assert "_mixar_task_lifetime_probe" in updated
        assert "if(MIXAR_PARALLEL_PYTHON_ABI)" in updated
