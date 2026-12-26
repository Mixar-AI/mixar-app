# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check operator return and callback boundaries in the actual app."""
import os
from pathlib import Path
import subprocess

from test_undo_isolation import BINARY

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("size", ["--small", "--large"])
@pytest.mark.parametrize("path", ["--in-place", "--reader"])
@pytest.mark.parametrize("windowed", [False, True])
def test_operator_matrices(tmp_path, size, path, windowed):
    binary = BINARY
    if not binary:
        pytest.skip("requires a Mixar binary")
    if windowed and os.getenv("MIXAR_QA_WINDOWED") != "1":
        pytest.skip("enable MIXAR_QA_WINDOWED=1 with an available desktop")
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path), BLENDER_USER_RESOURCES=str(tmp_path),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"))
    command = [str(binary), *([] if windowed else ["-b"]), "--factory-startup",
               "--disable-autoexec", "--offline-mode", "--python-exit-code", "1",
               "-P", str(ROOT / "tests/qa/undo_evaluation_e2e.py"), "--", size, path]
    result = subprocess.run(command, env=env, timeout=120, capture_output=True, text=True)
    assert result.returncode == 0 and "EVALUATION_OK" in result.stdout, (
        result.stdout[-2000:], result.stderr[-2000:])


@pytest.mark.parametrize("windowed", [False, True])
@pytest.mark.parametrize("case", ["--touch", "--sessions", "--fallback", "--forced", "--images"])
def test_mode_history(tmp_path, case, windowed):
    if windowed and os.getenv("MIXAR_QA_WINDOWED") != "1":
        pytest.skip("enable MIXAR_QA_WINDOWED=1 with an available desktop")
    binary = BINARY
    if not binary:
        pytest.skip("requires a Mixar binary")
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path), BLENDER_USER_RESOURCES=str(tmp_path),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"), MIXAR_UNDO_VERIFY="1",
               MIXAR_DEG_VERIFY="1", MIXAR_UNDO_VERIFY_USERS="1", MIXAR_UNDO_PROFILE="1")
    command = [str(binary), *([] if windowed else ["-b"]), "--factory-startup", "--disable-autoexec", "--offline-mode",
               "--python-exit-code", "1", "-P", str(ROOT / "tests/qa/undo_evaluation_e2e.py"),
               "--", case]
    result = subprocess.run(command, env=env, timeout=600 if windowed else 300, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert result.returncode == 0 and "EVALUATION_OK" in result.stdout, result.stdout[-3000:]
    if case == "--images":
        assert "IMAGE_WALK_OK" in result.stdout and result.stdout.count("IMAGE_WALK ") == 12
    elif case == "--forced":
        assert result.stdout.count("MUTATION_OK ") == 9
        assert result.stdout.count("FORCED_OK ") == 14
        clean = result.stdout.split("CLEAN_PUSH ")[1:]
        assert len(clean) == 14
        for step in clean:
            assert "dirty_meshes=0" in step.split("CLEAN_END")[0], step[:500]
    elif case == "--touch":
        assert result.stdout.count("MODE_TOUCH ") == 24
    elif case == "--sessions":
        assert result.stdout.count("MODE_HISTORY ") == 6
        assert result.stdout.count("UNDO_SESSIONS result=ok") >= 18
    else:
        assert "TOPOLOGY_REPLAY_OK" in result.stdout
        assert "CANVAS_RELOAD_OK" in result.stdout and "TWO_SCULPT_OWNERS_OK" in result.stdout
        for count in (2048, 2049):
            section = result.stdout.split(f"BOUNDARY {count}\n")[1].split("BOUNDARY_END")[0]
            assert f"mode_links={count}\n" in section
            if count == 2048:
                assert section.count("mode_links=1\n") == 2
        rig = result.stdout.split("RIG_LINKS\n")[1].split("RIG_END")[0]
        assert rig.count("mode_links=36\n") == 2
        steps = result.stdout.split("READER_STEP ")[1:]
        assert len(steps) == 54
        for step in steps:
            mode, batch, reference, direction = step.splitlines()[0].split()
            trace = step.split("READER_END")[0]
            if reference == "False" and batch == "False" and direction == "undo":
                assert "batch_declined=unsupported removal" in trace, (mode, trace)
            if batch == "True":
                assert "UNDO_SESSIONS result=ok" in trace, (mode, trace)
    assert "UNDO_LINKS result=ok" in result.stdout
    assert "result=mismatch" not in result.stdout


def run_verified_coverage(tmp_path, windowed, *options, collision=False):
    if not BINARY:
        pytest.skip("requires a Mixar binary")
    if windowed and os.getenv("MIXAR_QA_WINDOWED") != "1":
        pytest.skip("enable MIXAR_QA_WINDOWED=1 with an available desktop")
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path), BLENDER_USER_RESOURCES=str(tmp_path),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"), MIXAR_PER_TAB_UNDO="1",
               MIXAR_UNDO_SERIAL="0", MIXAR_UNDO_VERIFY="1", MIXAR_UNDO_PROFILE="1",
               MIXAR_UNDO_VERIFY_USERS="1", MIXAR_UNDO_TRACE_IDS="1", MIXAR_UNDO_REFERENCE="0")
    if collision:
        env["MIXAR_UNDO_TEST_COLLISION"] = "1"
    command = [str(BINARY), *([] if windowed else ["--background"]), "--factory-startup",
               "--python-exit-code", "1", "-P", str(ROOT / "tests/qa/undo_coverage_e2e.py")]
    if windowed:
        # -P runs before the window event loop, where a Quit operator is not handled.
        # Leave through the Python exit handler, as the evaluation replay does.
        command += ["--python-expr", "import sys; sys.exit(0)"]
    command += ["--", "--objects", "512", *options, "--out", str(tmp_path / "coverage")]
    proc = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=600, text=True, errors="replace")
    log = proc.stdout
    assert proc.returncode == 0 and "walks in place" in log, log[-3000:]
    for marker in ("UNDO_LINKS result=ok", "UNDO_USERS errors=0", "MIXAR_UNDO_ENCODE result=ok"):
        assert marker in log, marker
    assert "result=mismatch" not in log
    return log


@pytest.mark.parametrize("windowed", [False, True])
@pytest.mark.parametrize("replay", ["--review", "--inventory", "--sequences"])
def test_verified_coverage(tmp_path, replay, windowed):
    log = run_verified_coverage(tmp_path, windowed, replay)
    assert "/74 walks in place" in log
    if replay == "--review":
        assert "UNDO_REVIEW linked_reload candidate" in log and "UNDO_BASES result=ok" in log


def test_real_swap_collision(tmp_path):
    log = run_verified_coverage(tmp_path, False, "--case", "parent", collision=True)
    assert "UNDO_COLLISION owner=OB" in log and "count=1" in log
