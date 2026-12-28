# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run state and work checks together. Keep stderr boundaries around each operator."""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess

import pytest
from test_undo_isolation import BINARY

QA = Path(__file__).resolve().parents[1] / "qa"
evaluation = runpy.run_path(str(QA / "sparse_eval_e2e.py"))["press_evaluation"]
relations = runpy.run_path(str(QA / "graph_patch_e2e.py"))["press_relations"]
check = runpy.run_path(str(QA / "undo_press_cases.py"))["check_work"]


def press_work(lines, kind):
    if kind in {"link_data", "duplicate", "parent", "delete"}:
        assert any("MIXAR_DEG_EVAL stage=flush result=ok " in line for line in lines), kind
        assert not any("result=mismatch" in line or "result=invalid" in line for line in lines)
        if kind == "link_data":
            relations(lines)
            assert any("MIXAR_DEG result=patch " in line and "replaced=1" in line.split()
                       for line in lines), lines
        count = sum(int(line.split("evaluated_ids=")[1].split()[0]) for line in lines
                    if "MIXAR_DEG_EVAL evaluated_ids=" in line)
        assert count > 0, kind
        return count
    assert any("MIXAR_UNDO_ENCODE result=ok" in item and "probe=1" in item
               for item in lines), kind
    if kind == "noop":
        assert any("UNDO_PROFILE cursor_only=1" in item for item in lines), lines
    if kind not in {"batch", "reader"}:
        relations(lines)
        assert not any("MIXAR_DEG result=" in item for item in lines), kind
    if kind in {"selection", "active"}:
        layers = [item for item in lines if "MIXAR_DEG_EVAL layer=" in item]
        assert any("layer=delta restore=1 " in item for item in layers), layers
        for item in layers:
            assert "layer=delta " in item and int(item.split("targets=")[1].split()[0]) <= 8, item
        scenes = [item for item in lines if "MIXAR_DEG_EVAL scene=" in item]
        assert scenes and all("scene=delta " in item for item in scenes), scenes
    return evaluation(lines, kind)


def burst_edits(work):
    tokens = [r["token"] for r in work if r["kind"] == "burst"]
    assert [token.split(".")[2] for token in tokens] == ["undo"] * 5 + ["redo"] * 5
    return dict(zip(tokens, ["move"] + ["material"] * 8 + ["move"], strict=True))


def timer_edits(work, kind):
    tokens = [r["token"] for r in work if r["kind"] == kind]
    assert [token.split(".")[2] for token in tokens] == ["undo"] * 4 + ["redo"] * 4
    return dict(zip(tokens, ["move", "noop", "noop", "move"] * 2, strict=True))


def structural_edits(work, shape):
    steps = (["link_data"] if shape == "local" else
             ["mixed_move", "mixed_noop", "duplicate", "parent", "delete", "mixed_noop", "mixed_move"])
    rows = [row for row in work if row["kind"] in steps]
    assert [(row["kind"], row["token"].split(".")[2]) for row in rows] == (
        [(kind, "undo") for kind in reversed(steps)] + [(kind, "redo") for kind in steps])
    return {row["token"]: row["kind"].removeprefix("mixed_") for row in rows}


def validate(stderr, results):
    assert set(results) == {"linked", "linked_single", "local", "shared", "packed"}
    assert "result=mismatch" not in stderr and "reason=mismatch" not in stderr
    assert not re.search(r"UNDO_USERS errors=[1-9]|MIXAR_UNDO_ENCODE result=(?!ok\b)", stderr)
    expected = {}
    for shape, work in results.items():
        check(work)
        edits = burst_edits(work)
        kinds = {"burst", "material", "move", "selection", "active", "owned", "property", "fresh"}
        if shape in {"shared", "local"}:
            structural = structural_edits(work, shape)
            edits.update(structural)
            kinds.update(token.split(".")[1] for token in structural)
        if shape == "shared":
            selection = [row for row in work if row["kind"] == "selection"]
            assert [row["token"].split(".")[2] for row in selection] == ["undo"] * 20 + ["redo"] * 10
            kinds.update(("reader", "timer_plain", "timer_draw"))
            for kind in ("timer_plain", "timer_draw"):
                edits.update(timer_edits(work, kind))
        if shape != "local":
            kinds.add("batch")
        assert {(row["kind"], row["token"].split(".")[2]) for row in work} == {
            (kind, op) for kind in kinds for op in ("undo", "redo")}
        for row in work:
            token = row["token"]
            assert token.startswith(f"{shape}.{row['kind']}.") and token not in expected
            expected[token] = row, edits.get(token, row["kind"])
    crossings = set()
    current = None
    for line in stderr.splitlines():
        if line.startswith("PRESS_BEGIN "):
            assert current is None
            current = line.split()[1]
            lines = []
        elif line.startswith("PRESS_END "):
            assert current == line.split()[1]
            row, edit = expected.pop(current)
            assert any("UNDO_USERS errors=0" in item for item in lines), current
            assert any("UNDO_LINKS result=ok" in item for item in lines), current
            if current.startswith("packed."):
                assert not any("library_declined" in item for item in lines), current
            if row["kind"].startswith("timer_") and any(
                    "UNDO_PROFILE global_delta " in item and "layer=1" in item for item in lines):
                crossings.add((row["kind"], current.split(".")[2]))
            row["evaluated"] = press_work(lines, edit)
            current = None
        elif current:
            lines.append(line)
    assert not expected and current is None, expected
    assert crossings == {(kind, op) for kind in ("timer_draw", "timer_plain")
                         for op in ("undo", "redo")}, crossings


def test_structural_presses_require_verified_flush_and_surrounding_value_tiers():
    lines = ["MIXAR_DEG result=patch reason=ok added=1 removed=2 replaced=1",
             "MIXAR_DEG_EVAL stage=flush result=ok stock=2108 inert=1800",
             "MIXAR_DEG_EVAL evaluated_ids=291"]
    assert press_work(lines, "link_data") == 291
    no_replacement = [lines[0].replace("replaced=1", "replaced=0"), *lines[1:]]
    for bad in (lines[1:], lines[::2], no_replacement, lines + [
            "MIXAR_DEG_EVAL stage=flush result=mismatch opcode=66 stock=1 sparse=1"]):
        with pytest.raises(AssertionError):
            press_work(bad, "link_data")
    steps = ["mixed_move", "mixed_noop", "duplicate", "parent", "delete", "mixed_noop", "mixed_move"]
    rows = [dict(kind=kind, token=f"shared.{kind}.{op}.{i}")
            for op, items in (("undo", reversed(steps)), ("redo", steps))
            for i, kind in enumerate(items)]
    edits = structural_edits(rows, "shared")
    assert list(edits.values()).count("noop") == list(edits.values()).count("move") == 4
    with pytest.raises(AssertionError):
        structural_edits(rows[:2] + rows[3:], "shared")
    for kind in ("mixed_move", "mixed_noop"):
        with pytest.raises(AssertionError):
            check([dict(kind=kind, last_reused=3, relations=0, fallbacks=0,
                        translation_in_place=False, live_batch=True)])


def test_timer_checks_each_empty_push():
    rows = [dict(kind="timer_plain", token=f"shared.timer_plain.{op}.{i}")
            for i, op in enumerate(["undo"] * 4 + ["redo"] * 4)]
    assert list(timer_edits(rows, "timer_plain").values()) == ["move", "noop", "noop", "move"] * 2
    with pytest.raises(AssertionError):
        timer_edits(rows[:2] + rows[3:], "timer_plain")
    lines = ["MIXAR_UNDO_ENCODE result=ok probe=1", "UNDO_PROFILE cursor_only=1"]
    assert press_work(lines, "noop") == 0
    for bad in (lines[:1], lines + ["MIXAR_DEG_EVAL evaluated_ids=1"],
                lines + ["MIXAR_DEG result=patch reason=ok id=OB"]):
        with pytest.raises(AssertionError):
            press_work(bad, "noop")
    with pytest.raises(AssertionError):
        evaluation(["MIXAR_DEG_EVAL evaluated_ids=519"], "reader")


def test_burst_checks_middle_and_direction():
    rows = [dict(kind="burst", token=f"shared.burst.{op}.{i}", last_reused=10,
                 translation_in_place=True, live_batch=False, last_reread=0,
                 read_types={}, relations=0, fallbacks=0)
            for i, op in enumerate(["undo"] * 5 + ["redo"] * 5)]
    edits = burst_edits(rows)
    assert list(edits.values()) == ["move"] + ["material"] * 8 + ["move"]
    with pytest.raises(AssertionError):
        burst_edits(rows[:4] + rows[5:])
    with pytest.raises(AssertionError):
        evaluation(["MIXAR_DEG_EVAL evaluated_ids=33"], edits[rows[3]["token"]])
    rows[3].update(last_reread=1, read_types={"LA": 1})
    with pytest.raises(AssertionError):
        check(rows)


def test_deferred_history_requires_both_verified_refreshes():
    verify = runpy.run_path(str(QA / "large_scene/history_refresh.py"))["check"]
    marker = "UNDO_HISTORY_SNAPSHOT result=ok\n"
    start = marker + "GRAPH_BEGIN undo 0\n"
    quiet = "HISTORY_BEGIN quiet\n" + marker + "HISTORY_END quiet\n"
    edit = "HISTORY_BEGIN edit\n" + marker + "HISTORY_END edit\n"
    verify(start + quiet + edit)
    for body in (quiet, edit, marker + quiet + edit, quiet + edit.replace(marker, ""),
                 quiet.replace(marker, marker * 2) + edit,
                 quiet + edit.replace("result=ok", "result=mismatch")):
        with pytest.raises(AssertionError):
            verify(start + body)


def test_work_oracle_rejects_fallbacks():
    assert evaluation(["MIXAR_DEG_EVAL evaluated_ids=31"], "move") == 31
    with pytest.raises(AssertionError):
        evaluation(["MIXAR_DEG_EVAL evaluated_ids=519"], "batch")
    for lines in ([], ["MIXAR_DEG_EVAL evaluated_ids=0"],
                  ["MIXAR_DEG_EVAL evaluated_ids=42"] * 2):
        with pytest.raises(AssertionError):
            evaluation(lines, "move")
    with pytest.raises(AssertionError):
        relations(["MIXAR_DEG result=full reason=unsupported id=OB"])
    with pytest.raises(AssertionError):
        check([dict(kind="material", translation_in_place=False, live_batch=True)])


@pytest.mark.parametrize("kind", ["move", "material", "property", "owned", "active", "selection", "fresh"])
def test_value_press_requires_fresh_probe_and_bounded_work(kind):
    lines = ["MIXAR_UNDO_ENCODE result=ok probe=1", "MIXAR_DEG_EVAL evaluated_ids=2",
             "MIXAR_DEG_EVAL layer=delta restore=1 targets=2", "MIXAR_DEG_EVAL scene=delta inputs=0"]
    assert press_work(lines, kind) == 2
    row = dict(kind=kind, last_reused=10, translation_in_place=True, live_batch=False,
               last_reread=0, read_types={}, relations=0, fallbacks=0)
    check([row])
    for bad in (dict(last_reread=1), dict(read_types={"SC": 1}), dict(live_batch=True),
                dict(translation_in_place=False), dict(relations=1), dict(fallbacks=1)):
        with pytest.raises(AssertionError):
            check([{**row, **bad}])
    for bad in (lines[1:], lines + ["MIXAR_DEG result=full reason=unsupported"],
                lines + ["MIXAR_DEG result=patch reason=ok id=OB"],
                lines + ["MIXAR_DEG_EVAL evaluated_ids=512"]):
        with pytest.raises(AssertionError):
            press_work(bad, kind)
    if kind in {"active", "selection"}:
        for bad in ("MIXAR_DEG_EVAL scene=copy inputs=0",
                    "MIXAR_DEG_EVAL layer=delta restore=1 targets=512"):
            with pytest.raises(AssertionError):
                press_work(lines + [bad], kind)


@pytest.mark.parametrize("windowed", [False, True])
def test_per_press_reader_and_graph(tmp_path, windowed):
    if not BINARY:
        pytest.skip("requires MIXAR_APP")
    if windowed and os.getenv("MIXAR_QA_WINDOWED") != "1":
        pytest.skip("requires an available desktop and MIXAR_QA_WINDOWED=1")
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path), BLENDER_USER_RESOURCES=str(tmp_path),
               MIXAR_PER_TAB_UNDO="1", MIXAR_UNDO_VERIFY="1", MIXAR_UNDO_VERIFY_USERS="1",
               MIXAR_UNDO_PROFILE="1", MIXAR_DEG_TRACE="1", MIXAR_DEG_EVAL_TRACE="1",
               MIXAR_DEG_EVAL_VERIFY="1", MIXAR_DEG_VERIFY="1")
    command = [str(BINARY), *([] if windowed else ["-b"]), "--factory-startup",
               "--disable-autoexec", "--offline-mode", "--python-exit-code", "1",
               "-P", str(QA / "undo_coverage_e2e.py"), "--", "--presses", "--out", str(tmp_path)]
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=300)
    (tmp_path / "trace.log").write_text(result.stderr)
    assert result.returncode == 0 and "UNDO_PRESSES_OK" in result.stdout, (
        result.stdout[-3000:], result.stderr[-3000:])
    path = tmp_path / "presses.json"
    results = json.loads(path.read_text())
    validate(result.stderr, results)
    path.write_text(json.dumps(results, indent=2))
