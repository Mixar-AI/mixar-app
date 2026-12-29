# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check post-warm-up leak detection and fail-closed replay without a desktop."""
import json
import subprocess
import sys

import pytest

import windows_memory_soak_e2e as soak
from large_scene.soak_metrics import OPEN_WARMUP, WARMUP, check

ROUNDS = WARMUP + 20


def series(rounds=ROUNDS):
    return [dict(round=i, pid=123, rss=900 << 20, private=600 << 20, handles=530,
                 gdi=60, user=110, threads=32, maps=1400) for i in range(1, rounds + 1)]


@pytest.mark.parametrize("key", ["private", "rss", "handles", "gdi", "user", "threads", "maps"])
def test_steady_growth(key):
    rows = series()
    for i, row in enumerate(rows):
        row[key] += i * (1024 ** 2 if key in ("private", "rss") else 1)
    result = check(rows, ROUNDS, "linux" if key == "maps" else "win32")
    assert result["failures"] == [key]
    if key in ("private", "rss"):
        assert result["kib_per_round"][key] == 1024


def test_noise_and_warmup():
    rows = series()
    for i, row in enumerate(rows):
        row["rss"] += (i % 3 - 1) * 3 * 1024 ** 2
        row["private"] += min(i, WARMUP) * (32 << 20) + i * (128 << 10)
        row["handles"] += i % 2
    assert not check(rows, ROUNDS, "win32")["failures"]


def test_one_late_cache_fill():
    rows = series()
    for row in rows[-8:]:
        row["private"] += 128 << 20
        row["threads"] += 8
    assert not check(rows, ROUNDS, "win32")["failures"]


def test_known_handles():
    rows = series()
    for i, row in enumerate(rows):
        row["handles"] = 1000 + 2 * i
    assert check(rows, ROUNDS, "win32")["failures"] == ["handles"]
    assert not check(rows, ROUNDS, "win32", 4)["failures"]
    for i, row in enumerate(rows):
        row["handles"] = 1000 + 6 * i
    assert check(rows, ROUNDS, "win32", 4)["failures"] == ["handles"]


def test_missing_samples():
    rows = series()
    with pytest.raises(ValueError):
        check(rows[:-1], ROUNDS, "darwin")
    with pytest.raises(ValueError):
        check([rows[1], *rows[1:]], ROUNDS, "linux")
    del rows[0]["user"]
    with pytest.raises(ValueError):
        check(rows, ROUNDS, "win32")


def test_failed_children_do_not_stop_replay(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QA_SCENARIO_OUT", str(tmp_path))
    monkeypatch.setenv("MIXAR_SOAK_CASES", "undo_redo,autosave,select_toggle,open_file")
    monkeypatch.setattr(soak, "binary", lambda: sys.executable)

    def launch(root, mode, command, timeout, gpu=False):
        if mode == "bare":
            root.mkdir(parents=True)
            (root.parent / "fixture.blend").write_bytes(b"fixture")
            return
        job = json.loads((root / "job.json").read_text())
        case, = job["cases"]
        if case == "undo_redo":
            raise subprocess.TimeoutExpired(command, timeout)
        with (root / "samples.jsonl").open("w") as stream:
            for row in series(job["soak"]):
                stream.write(json.dumps(row) + "\n")
        if case != "select_toggle":
            (root / "complete").touch()
        if case == "autosave":
            raise RuntimeError("app exited with 2")

    monkeypatch.setattr(soak.run, "launch", launch)
    assert soak.main([]) == 1
    report = json.loads(next(tmp_path.glob("soak-*/results.json")).read_text())
    rows = report["results"]
    assert [bool(row["failures"]) for row in rows] == [True, True, True, False]
    assert len(rows[-1]["samples"]) == OPEN_WARMUP + 2 * (ROUNDS - WARMUP)
    assert len(capsys.readouterr().out.splitlines()) < 60


def test_warmup_is_per_case():
    rounds = OPEN_WARMUP + 40
    settling, leaking = series(rounds), series(rounds)
    for i, (a, b) in enumerate(zip(settling, leaking)):
        a["private"] += min(i, OPEN_WARMUP) * (2 << 20)
        b["private"] += i * (1 << 20)
    assert not check(settling, rounds, "win32", warmup=OPEN_WARMUP)["failures"]
    assert check(leaking, rounds, "win32", warmup=OPEN_WARMUP)["failures"] == ["private"]
