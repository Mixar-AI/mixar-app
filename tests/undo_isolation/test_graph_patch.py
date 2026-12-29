# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

from pathlib import Path
import re
import runpy
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "src/source/blender/depsgraph/intern/builder"


@pytest.mark.parametrize("case", ["work", "edges", "capture", "visibility", "stack", "membership", "passes", "prune"])
def test_graph_patch_native(tmp_path, case):
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("No C++ compiler")
    binary = tmp_path / "graph_patch"
    source = Path(__file__).with_name(f"graph_patch_{case}.cc")
    if case == "prune":
        implementation = (BUILDER / "deg_builder_remove_noop.cc").read_text()
        for header in re.findall(r'^#include "([^"]+)"', implementation, re.M):
            stub = tmp_path / header
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.touch()
    subprocess.run([compiler, "-I", tmp_path, "-std=c++20", "-Wall", "-Werror", "-O2", "-I", BUILDER,
                    source, "-o", binary], check=True)
    subprocess.run([binary], check=True)


def owner_records(record):
    edits = runpy.run_path(str(ROOT / "tests/qa/graph_patch_edits.py"))
    records = []
    for key, _ in edits["schedule"](73):
        for prefix in ("edit_", "undo_", "redo_"):
            case = record(prefix + key, "patch", "ok")
            case[1] += " noop=1 replaced=0" if key == "repeat" else " noop=0 replaced=1"
            case.insert(2, "MIXAR_VIS result=local changed=1 operations=8 ms=0.08")
            records.extend(case)
    return records


def test_edit_pairs_and_combined_replay():
    edits = runpy.run_path(str(ROOT / "tests/qa/graph_patch_edits.py"))
    for seed in range(30):
        schedule = dict(edits["schedule"](seed))
        assert set(schedule) == edits["EDITS"]
        assert list(schedule).index("bevel_add") < list(schedule).index("mute")
        assert list(schedule).index("mute") < list(schedule).index("unmute") < list(schedule).index("bevel_remove")
        assert set(schedule["combined"]) == {a for a, b in edits["PAIRS"]} | {"repeat"}
        assert set(schedule["reverse"]) == {b for a, b in edits["PAIRS"]}
        for a, b in edits["PAIRS"]:
            assert list(schedule).index(a) < list(schedule).index(b)


def test_replay_refuses_silent_fallback_and_mismatch():
    summary = runpy.run_path(str(ROOT / "tests/qa/graph_patch_e2e.py"))["summary"]

    def record(case, result, reason):
        return [f"PATCH_CASE {case}",
                f"MIXAR_DEG result={result} reason={reason} patch_ms=1 total_ms=2",
                f"PATCH_TIME {case} 3"]

    records = record("parent", "full", "dependency")
    with pytest.raises(AssertionError):
        summary(records, "verify")
    for case in ["linked", "duplicate", "delete_linked", "delete", "middle_delete", "add",
                 "subtree_add", "subtree_delete"]:
        records.extend(record(case, "patch", "ok"))
    records.extend(record("opaque_edit", "patch", "ok"))
    for case in ("batch_add", "batch_delete", "shared_shader", "multi_add",
                 "multi_delete", "opaque_neighbor"):
        records.extend(record(case, "patch", "ok"))
    with pytest.raises(AssertionError):
        summary(records, "verify")
    records.extend(owner_records(record))
    summary(records, "verify")
    with pytest.raises(AssertionError):
        summary(records + ["MIXAR_DEG_EVAL stage=0 result=mismatch"], "verify")
    with pytest.raises(AssertionError):
        summary([line.replace("VIS result=local", "VIS result=full") for line in records], "verify")
    with pytest.raises(AssertionError):
        summary([line.replace("noop=1", "noop=0") for line in records], "verify")
    with pytest.raises(AssertionError):
        summary([line.replace("replaced=1", "replaced=0") for line in records], "verify")
    with pytest.raises(AssertionError):
        summary([line for line in records if line != "PATCH_CASE redo_assign"], "verify")
    with pytest.raises(AssertionError):
        summary(records + record("opaque_edit", "full", "opaque_builder"), "verify")
    with pytest.raises(AssertionError):
        summary(records + record("undo", "full", "mismatch"), "verify")
    summary(record("add", "full", "forced"), "full")


def test_artist_replay_timing_and_recovery(capsys):
    replay = runpy.run_path(str(ROOT / "tests/qa/graph_patch_e2e.py"))
    summary = replay["summary"]
    assert replay["options"](["--artist", "--empty-animdata"]).empty_animdata

    def case(name, result="patch", reason="ok", times="capture_ms=8 compare_ms=3 patch_ms=28"):
        return [f"PATCH_CASE {name}",
                f"MIXAR_DEG result={result} reason={reason} id=OBAssembly {times} total_ms=30",
                f"PATCH_TIME {name} 31"]

    old = case("artist_baseline", "full", "budget", "capture_ms=28 patch_ms=0")
    summary(old, "trace", baseline=True)
    assert "refusal_lower_bound" in capsys.readouterr().out
    with pytest.raises(AssertionError):
        summary(case("artist_baseline"), "trace", baseline=True)
    records = case("artist_baseline") + owner_records(case)
    for parent in ("animated_parent", "root_parent"):
        for edit in ("linked", "duplicate", "delete_linked", "delete"):
            records.extend(case(parent + "_" + edit))
    for edit in ("hidden_add", "excluded_add", "hidden_delete", "excluded_delete"):
        records.extend(case(edit))
    records.extend(case("opaque_edit"))
    with pytest.raises(AssertionError):
        summary(records, "trace")
    records.extend(case("artist_recovery"))
    with pytest.raises(AssertionError):
        summary(records, "trace")
    for change, recovery in (("install_blocker", "property_neighbor"),
                             ("clear_blocker", "cache_recovery"),
                             ("property_edit", "property_recovery")):
        records.extend(case(change, "full", "property_links",
                            "capture_ms=10 patch_ms=0 full_ms=900 refusal_ms=14"))
        records.extend(case(recovery))
    summary(records, "trace")
    with pytest.raises(AssertionError):
        summary(records + old, "verify")
    for before, after in (("refusal_ms=14", "refusal_ms=140"), ("compare_ms=3", "compare_ms=38"),
                          ("patch_ms=28", "patch_ms=31"), ("patch_ms=28", "patch_ms=101"), ("edit_assign 31", "edit_assign 120")):
        with pytest.raises(AssertionError):
            summary([line.replace(before, after) for line in records], "trace")


def test_bevel_visibility_is_independent_of_undo_revision():
    from types import SimpleNamespace as NS

    replay = runpy.run_path(str(ROOT / "tests/qa/graph_patch_edits.py"))
    bevel = NS(show_viewport=True)
    obj = NS(parent=None, modifiers={"Local Bevel": bevel},
             data=NS(materials=[NS(original=NS(name="Finish"))]))
    for visible in (True, False):
        state = replay["OwnerState"](False, None, True, "Finish", False, False, 17, visible)
        bevel.show_viewport = visible
        replay["check_evaluated"](obj, state)
        bevel.show_viewport = not visible
        with pytest.raises(AssertionError):
            replay["check_evaluated"](obj, state)


def test_small_editor_requires_complete_replay_and_clean_oracles():
    replay = runpy.run_path(str(ROOT / "tests/qa/graph_patch_e2e.py"))
    opts = replay["options"](["--editor"])
    assert (opts.objects, opts.steps) == (10, 600)
    assert replay["options"](["--editor", "--objects", "0"]).objects == 0
    validate = replay["EDITOR"]["validate"]
    lines = ([f"PATCH_STEP {i} add Scene 1" for i in range(1, 601)] +
             ["MIXAR_DEG result=patch reason=ok", "MIXAR_DEG_EVAL stage=0 result=ok", "PATCH_DONE 11"])
    validate(lines, 600, "verify")
    for broken in (lines[:-1], lines[1:], lines + ["MIXAR_DEG_EVAL stage=0 result=mismatch"],
                   lines + ["MIXAR_DEG result=full reason=mismatch detail=relation_order"],
                   lines + ["MIXAR_DEG_EVAL stage=scene result=invalid"]):
        with pytest.raises(AssertionError):
            validate(broken, 600, "verify")


def test_arrival_matrix_requires_shared_mesh_and_first_use():
    arrivals = runpy.run_path(str(ROOT / "tests/qa/graph_patch_arrivals.py"))
    records = arrivals["records"]()
    for kind in ("mesh", "opaque", "image", "group", "material", "action", "driver", "key"):
        assert {f"arrival_first_{kind}", f"arrival_shared_{kind}"} <= records
    records.update({"arrival_last_opaque", "arrival_last_lights"})
    records.update({"arrival_first_base", "arrival_swap", "arrival_last_base", "arrival_return_base"})
    lines = []
    for name in sorted(records):
        result = ("full reason=visibility_root added=0" if name.endswith("_base") else
                  "patch reason=ok added=1" if "_shared_" in name else "patch reason=ok added=6")
        result += (" unit_added=1" if name == "arrival_shared_lights" else " unit_added=2")
        result += " unit_removed=2"
        lines += ["PATCH_CASE " + name, "MIXAR_DEG result=" + result, "PATCH_TIME " + name + " 1"]
    validate = arrivals["validate"]
    validate(lines, "verify")
    for missing in ("arrival_first_action", "arrival_shared_driver", "arrival_reuse_image"):
        with pytest.raises(AssertionError):
            validate([line for line in lines if missing not in line], "verify")
    for field in ("result=patch", "added=1", "added=6", "unit_added=1", "unit_added=2", "unit_removed=2"):
        with pytest.raises(AssertionError):
            validate([line.replace(field, "result=full" if field.startswith("result") else "added=0")
                      for line in lines], "verify")


def test_walk_rejects_equal_but_rebuilt_history():
    replay = runpy.run_path(str(ROOT / "tests/qa/graph_patch_e2e.py"))
    opt = replay["options"](["--walk", "--steps", "0"])
    walk = replay["WALK"]
    validate = walk["validate"]
    ok = "MIXAR_DEG result=patch reason=ok seeded=1 limit=verify"
    full = "MIXAR_DEG result=full reason=property_links seeded=1 limit=verify"
    lines = ["PATCH_WALK_BEGIN"]

    def record(name, event):
        lines.extend(["PATCH_CASE " + name, event, "PATCH_TIME " + name + " 1"])

    for _ in range(2):
        record("blocker", full)
        record("recovery", ok)
    for name in walk["schedule"](opt.seed, opt.steps):
        record("edit_" + name, ok)
        for direction in walk["HISTORY"]:
            record(direction + "_" + name, ok)
    validate(lines, opt)
    # A reader event must not excuse loss of the retained graph.
    rebuilt = lines.copy()
    pos = rebuilt.index("PATCH_CASE undo_add") + 1
    rebuilt[pos] = full.replace("property_links", "baseline")
    with pytest.raises(AssertionError):
        validate(rebuilt, opt)
    rebuilt.insert(pos, "UNDO_PROFILE reader_inclusive ms=1")
    with pytest.raises(AssertionError):
        validate(rebuilt, opt)
    for change in ("seeded=0 limit=verify", "seeded=1 limit=initial"):
        with pytest.raises(AssertionError):
            validate([line.replace("seeded=1 limit=verify", change) for line in lines], opt)
    for label in ("undo_roof", "redo_wrap", "edit_driver", "recovery"):
        broken = lines.copy()
        broken[broken.index("PATCH_CASE " + label) + 1] = full.replace("property_links", "opaque_builder")
        with pytest.raises(AssertionError):
            validate(broken, opt)
    with pytest.raises(AssertionError):
        validate(lines + ["MIXAR_DEG result=full reason=baseline"], opt)


def test_operator_census_rejects_missed_edits_and_persistent_refusals():
    replay = runpy.run_path(str(ROOT / "tests/qa/graph_patch_e2e.py"))
    opts = replay["options"](["--operators", "--seed", "78", "--steps", "5"])
    operators = replay["OPERATORS"]
    validate = operators["validate"]
    ok = "MIXAR_DEG result=patch reason=ok seeded=1 limit=verify noop=0"
    full = "MIXAR_DEG result=full reason=identity seeded=1 limit=verify noop=0"
    lines = []

    def record(name, event):
        lines.extend(["PATCH_CASE " + name, event, "PATCH_TIME " + name + " 1"])

    for name in operators["schedule"](opts.seed, opts.steps):
        record(name, ok if name in operators["LOCAL"] else full)
        record("neighbor_" + name, ok)
        if name != "scene_copy":
            for prefix in ("undo_", "redo_", "return_"):
                record(prefix + name, ok if name in operators["LOCAL"] else full)
    validate(lines, opts)
    for name, row in (("instance_external", full), ("nested_remove", full), ("link_data", ""),
                      ("link_data", full), ("nodes", full), ("undo_nodes", full), ("redo_nodes", full),
                      ("paste", ok.replace("noop=0", "noop=1")), ("neighbor_rigid", full),
                      ("neighbor_particle", full), ("member_hide", ok.replace("verify", "initial")),
                      ("redo_paste", full), ("undo_armature", full.replace("identity", "mismatch"))):
        broken = lines.copy()
        broken[broken.index("PATCH_CASE " + name) + 1] = row
        with pytest.raises(AssertionError):
            validate(broken, opts)

def test_pruned_inputs_require_verified_first_last_and_regained_consumers():
    replay = runpy.run_path(str(ROOT / "tests/qa/graph_patch_e2e.py"))
    pruning = replay["PRUNING"]
    assert set(pruning["EDITS"]) <= set(replay["WALK"]["schedule"](19, 0))
    records = []
    patch = "MIXAR_DEG result=patch reason=ok limit=verify noop=0"
    for kind in pruning["KINDS"]:
        for step in pruning["STEPS"]:
            name = f"prune_{kind}_{step}"
            records.extend(["PATCH_CASE " + name, patch, "PATCH_TIME " + name + " 1"])
    pruning["validate"](records)
    for case in ("action_first", "mesh_last", "shader_regain", "action_gap_drop"):
        for failure in ("", patch.replace("patch", "full"), patch.replace("noop=0", "noop=1")):
            broken = records.copy()
            broken[broken.index("PATCH_CASE prune_" + case) + 1] = failure
            with pytest.raises(AssertionError):
                pruning["validate"](broken)
