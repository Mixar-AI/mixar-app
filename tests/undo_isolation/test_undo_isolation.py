# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Runs the per-tab undo isolation lab inside a built Mixar bundle.

Skipped unless a bundle is found: ``MIXAR_APP`` (path to ``Mixar.app`` or
its ``MacOS/Mixar`` binary) or the repo's own ``build/Dev/bin/Mixar.app``.
The ``document`` contract is what the build does with ``MIXAR_PER_TAB_UNDO``
off (whole-document undo); the ``isolation`` contract is what it does with
the flag on (M2: a press in a tab restores that tab only). Both must pass.
"""

from __future__ import annotations

import json
import os
import pathlib
import runpy
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
LAB = HERE / "undo_isolation_lab.py"


def _binary() -> pathlib.Path | None:
    candidates = []
    if os.environ.get("MIXAR_APP"):
        candidates.append(pathlib.Path(os.environ["MIXAR_APP"]))
    root = REPO / "build" / "Dev" / "bin"
    if sys.platform == "darwin":
        candidates.append(root / "Mixar.app")
    elif sys.platform == "win32":
        candidates.extend(folder / "Mixar.exe" for folder in
                          (root, root / "Release", root / "RelWithDebInfo", root / "Debug"))
    else:
        candidates.extend((root / "mixar", root / "Mixar"))
    for c in candidates:
        if c.is_dir() and c.suffix == ".app":
            c = c / "Contents" / "MacOS" / "Mixar"
        if c.is_file() and os.access(c, os.X_OK):
            return c
    return None


BINARY = _binary()
pytestmark = pytest.mark.skipif(BINARY is None, reason="no Mixar bundle (set MIXAR_APP or build build/Dev)")


def run_lab(expect: str, tmp_path: pathlib.Path, per_tab: bool) -> dict:
    env = dict(os.environ, MIXAR_UNDO_LAB_EXPECT=expect, MIXAR_UNDO_LAB_OUT=str(tmp_path))
    # Per-tab undo is ON by default (M5); MIXAR_PER_TAB_UNDO=0 turns it off for the
    # session. The document contract runs with it OFF (the classic whole-document
    # undo), the isolation contract with it ON.
    env["MIXAR_PER_TAB_UNDO"] = "1" if per_tab else "0"
    proc = subprocess.run(
        [str(BINARY), "--background", "--factory-startup", "--python", str(LAB)],
        env=env, capture_output=True, text=True, timeout=300,
    )
    lines = [l for l in proc.stdout.splitlines() if l.startswith(("M0 ", "M1 "))]
    sys.stdout.write("\n".join(lines) + "\n")
    report_path = tmp_path / "report.json"
    assert report_path.exists(), f"no report; rc={proc.returncode}\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
    report = json.loads(report_path.read_text())
    report["returncode"] = proc.returncode
    return report


def test_document_wide_undo_is_what_the_build_does_without_the_flag(tmp_path):
    report = run_lab("document", tmp_path, per_tab=False)
    failed = [v for v in report["verdicts"] if not v["ok"]]
    assert not failed, failed
    assert report["returncode"] == 0


def test_per_tab_isolation_with_the_flag(tmp_path):
    report = run_lab("isolation", tmp_path, per_tab=True)
    failed = [v for v in report["verdicts"] if not v["ok"]]
    assert not failed, failed
    assert report["returncode"] == 0


@pytest.mark.parametrize("serial", ["0", "1"])
def test_capture_boundary(tmp_path, serial):
    scenario = REPO / "tests/qa/undo_capture_boundary_e2e.py"
    env = dict(os.environ, MIXAR_UNDO_SERIAL=serial, MIXAR_UNDO_VERIFY="1",
               BLENDER_USER_RESOURCES=str(tmp_path))
    proc = subprocess.run([str(BINARY), "-b", "--factory-startup", "--disable-autoexec",
                           "--offline-mode", "--python-exit-code", "1", "-P", str(scenario)],
                          env=env, capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, (proc.stdout[-2000:], proc.stderr[-2000:])
    records = [s for s in proc.stderr.splitlines() if s.startswith("MIXAR_UNDO_ENCODE ")]
    assert records and all("result=ok " in s for s in records), records
    assert proc.stdout.count("CAPTURE ") == 6


@pytest.mark.parametrize("variant", ["--measure", "--measure-driver", "--measure-material"])
def test_large_scene_against_serial(tmp_path, variant):
    fixture = REPO / "build/np/fixture.blend"
    if not fixture.is_file():
        pytest.skip("requires the 30,000-object benchmark document")
    script = REPO / "tests/qa/undo_capture_boundary_e2e.py"
    env = dict(os.environ, MIXAR_UNDO_SERIAL="0", MIXAR_UNDO_VERIFY="1",
               MIXAR_UNDO_PROFILE="1", MIXAR_OUTLINER_VERIFY="1", MIXAR_DEG_TRACE="1",
               BLENDER_USER_RESOURCES=str(tmp_path), BLENDER_USER_CONFIG=str(tmp_path / "config"))
    proc = subprocess.run([str(BINARY), "-b", "--factory-startup", "--disable-autoexec",
                           "--offline-mode", "--python-exit-code", "1", str(fixture),
                           "-P", str(script), "--", variant], env=env,
                          stderr=subprocess.STDOUT, stdout=subprocess.PIPE, text=True, timeout=300)
    log = proc.stdout
    assert proc.returncode == 0 and "HEADLESS_MEDIAN_MS" in log, log[-2000:]
    for prefix in ["MIXAR_UNDO_ENCODE", "UNDO_INVENTORY", "UNDO_SPARSE_PLAN"]:
        lines = [s for s in log.splitlines() if s.startswith(prefix + " ")]
        assert lines and all("result=ok" in s for s in lines), lines
    walks = log.split("BEGIN_WALKS\n")[1].split("END_WALKS\n")[0]
    assert walks.count("reread=0 reason=in place") == 20
    assert "MIXAR_DEG result=" not in walks
    if variant != "--measure-material":
        assert "MIXAR_OUTLINER_PATCH" in log
        assert "MIXAR_OUTLINER_RETAIN result=mismatch" not in log


def test_layered_page_history(tmp_path):
    import re
    qa = REPO / "tests/qa/large_scene"
    fixture = tmp_path / "layered.blend"
    env = dict(os.environ, MIXAR_UNDO_VERIFY="1", MIXAR_UNDO_PROFILE="1",
               BLENDER_USER_RESOURCES=str(tmp_path), MIXAR_USER_RESOURCES=str(tmp_path))
    command = [str(BINARY), "-b", "--factory-startup", "--disable-autoexec",
               "--offline-mode", "--python-exit-code", "1"]
    subprocess.run([*command, "-P", str(qa / "make_scene.py"), "--", "--small", "--production",
                    "--objects", "2400", "--polygons", "12000", "--materials", "64",
                    "--out", str(fixture)], env=env, timeout=180, check=True)
    proc = subprocess.run([*command, str(fixture), "-P", str(qa / "history.py")],
                          env=env, capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0 and "PAGE_HISTORY_OK" in proc.stdout, proc.stderr[-2000:]
    records = [s for s in proc.stderr.splitlines() if s.startswith("MIXAR_UNDO_ENCODE ")]
    assert records and all("result=ok " in s for s in records), records
    assert re.search(r"shared_headers=[1-9]", proc.stderr)
    assert 12 * 2400 <= int(re.search(r" pins=(\d+)", proc.stderr)[1]) <= 14 * 2400
    probe = subprocess.run([*command, str(fixture), "-P", str(qa / "page_probe.py")],
                           env=env, capture_output=True, text=True, timeout=180)
    assert probe.returncode == 0 and "PAGE_PROBE_OK" in probe.stdout, probe.stderr[-2000:]
    walks = [part for part in probe.stderr.split("MIXAR_UNDO_ENCODE ")[1:]
             if "probe=1" in part.splitlines()[0]]
    assert len(walks) == 2
    for part in walks:
        assert part.startswith("result=ok ") and re.search(r"shared_headers=[1-9]", part), part[:500]


@pytest.mark.parametrize("variant", ["--select", "--reader"])
def test_uninterrupted_history_walk(tmp_path, variant):
    """Exercise the optimized inventory and the two independent reference counts."""
    qa = REPO / "tests/qa/large_scene"
    fixture = tmp_path / "burst.blend"
    env = dict(os.environ, BLENDER_USER_RESOURCES=str(tmp_path), MIXAR_USER_RESOURCES=str(tmp_path),
               MIXAR_UNDO_WALK="1", MIXAR_UNDO_PAGE_PROBE="1", MIXAR_UNDO_PROFILE="1",
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"))
    command = [str(BINARY), "-b", "--factory-startup", "--disable-autoexec",
               "--offline-mode", "--python-exit-code", "1"]
    subprocess.run([*command, "-P", str(qa / "make_scene.py"), "--", "--small", "--production",
                    "--objects", "4300", "--polygons", "21500", "--materials", "64",
                    "--out", str(fixture)], env=env, timeout=180, check=True)
    env.update(MIXAR_UNDO_VERIFY="1", MIXAR_UNDO_VERIFY_USERS="1",
               MIXAR_UNDO_GRAPH="verify")
    proc = subprocess.run([*command, str(fixture), "-P", str(qa / "burst.py"), "--", variant],
                          env=env, capture_output=True, text=True, timeout=300)
    log = proc.stdout + proc.stderr
    assert not proc.returncode and "HEADLESS_BURST_MS" in log, log[-2000:]
    assert "result=mismatch" not in log
    assert "HEADLESS_VIEWPORT 4300 " in log
    assert f"HEADLESS_GRAPH (40, {40 if variant == '--reader' else 0})" in log
    metrics = runpy.run_path(str(qa / "graph_metrics.py"))
    rows = metrics["steps"](proc.stderr, 20)
    assert all(row["builds"] == 0 for row in rows.values()), rows
    assert "first read (0, 0)" in log and "INTERMEDIATE_READER_OK" in log
    if variant == "--reader":
        assert log.count("UNDO_PROFILE batch_publish ") == 42
    else:
        assert log.count("MIXAR_DEG_EVAL stage=scene result=ok") == 42
        assert log.count("UNDO_PROFILE parallel_users=") == 42
        assert log.count("UNDO_USERS errors=0") == 42
    runpy.run_path(str(qa / "history_refresh.py"))["check"](proc.stderr)
    assert log.count("UNDO_OWNER_TRACE result=ok") >= 40
    checks = [line for line in log.splitlines() if line.startswith("MIXAR_UNDO_ENCODE ")]
    assert len(checks) >= 60 and all("result=ok " in line for line in checks)
