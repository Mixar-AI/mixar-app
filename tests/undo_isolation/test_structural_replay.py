# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Check press accounting and stock-derived work limits without an app."""

import runpy
from pathlib import Path

import pytest

PROBE = runpy.run_path(str(Path(__file__).parents[1] / "qa/undo_structural_probe.py"))


def test_reader_population_and_units():
    row = PROBE["counters"]([
        "UNDO_PROFILE retained_pending=48 retained_geometry=3 created_pending=48 created_full=48",
        "UNDO_PROFILE retained_key_pairs=16",
        "UNDO_PROFILE history_index_hit=1",
        "UNDO_PROFILE swap_cached_views=21",
        "UNDO_PROFILE swap_python_wait ms=1.5",
        "UNDO_PROFILE swap_replaced=21 swap_new=0 swap_removed=0",
        "MIXAR_DEG_EVAL scheduler=stock modified=2494 owners=2874",
        "MIXAR_DEG_BOUNDARY side=live_only target_uid=13 operation=SHADING",
        "MIXAR_DEG result=patch reason=ok added=37 removed=39 unit_added=12 unit_removed=9",
    ])
    assert row["retained_geometry"] == 3 and row["retained_pending"] == 48
    assert row["created_pending"] == row["created_full"] == 48
    assert row["retained_key_pairs"] == 16
    assert len(row["boundaries"]) == 1 and "target_uid=13" in row["boundaries"][0]
    assert len(row["swaps"]) == 3 and "swap_python_wait ms=1.5" in row["swaps"][1]
    assert row["history_index_hit"] == row["dense_schedules"] == 1
    assert (row["unit_added"], row["unit_removed"]) == (12, 9)


def test_press_boundaries():
    lines = []
    for i, (direction, step) in enumerate(PROBE["schedule"]()):
        adds = (step, direction) in {("duplicate", "redo"), ("delete", "undo")}
        reads = 12 if adds or step == "delete" else 0
        lines += [f"STRUCT_BEGIN {i}", f"UNDO_PROFILE decoded_meshes={reads}",
                  f"UNDO_PROFILE reused=610 reread=24 reason=membership ME={reads}",
                  "UNDO_PROFILE probe_pinned_bytes=500000 pinned_blocks=2 fragment_hits=1",
                  "MIXAR_UNDO_ENCODE result=ok uid=0 probe=1", "UNDO_USERS errors=0",
                  "MIXAR_DEG result=patch reason=ok added=24 removed=24 replaced=11 "
                  "animated_stacks=1 sealed_shading=2",
                  "UNDO_PROFILE batch_publish ms=1", "MIXAR_DEG_EVAL layer=patch",
                  "MIXAR_DEG_EVAL reader_bases=512 retained=512 clean=512 added=0 removed=0",
                  "MIXAR_DEG_EVAL stage=flush result=ok count=5",
                  "MIXAR_DEG_EVAL evaluated_ids=17", "MIXAR_DEG_EVAL evaluated_ids=2",
                  'STRUCT_END {"press":%d,"direction":"%s","step":"%s","result":"FINISHED"}'
                  % (i, direction, step)]
    parse, check = PROBE["parse"], PROBE["check"]
    rows = parse("\n".join(lines))
    check(rows)
    check(rows, "heavy")
    # Pending Object masks precede suppression. Only actual geometry updates count.
    linked = [dict(row, stock_group_users=2, retained_geometry=1, updated_ids=[],
                   updates={"SCENE": {"geometry": 1}, "COLLECTION": {"geometry": 22}})
              for row in rows]
    check(linked, "dependencies")
    assert (linked[10]["step"], linked[10]["direction"]) == ("parent", "redo")
    parent = dict(linked[10], copy_meshes=list(range(12)),
                  updated_ids=[("MESH", i, f"copy{i}", True) for i in range(12)],
                  updates={"OBJECT": {"geometry": 12}, "MESH": {"geometry": 12},
                           "KEY": {"geometry": 1}})
    check([*linked[:10], parent, *linked[11:]], "dependencies")
    for bad in (dict(mesh_reads=1, mesh_owners=1, mesh_uids=[3]),
                dict(updated_ids=[("MESH", 99, "original", True)]),
                dict(updates={"OBJECT": {"geometry": 13}}),
                dict(updates={"KEY": {"geometry": 2}})):
        with pytest.raises(AssertionError):
            check([*linked[:10], dict(parent, **bad), *linked[11:]], "dependencies")
    assert linked[3]["step"] == "unlink"
    for kind in ("OBJECT", "MESH", "CURVE", "KEY"):
        with pytest.raises(AssertionError):
            check([*linked[:3], dict(linked[3], updates={kind: {"geometry": 1}}), *linked[4:]],
                  "dependencies")
    animated = [dict(r, copy_slots=[4], copy_meshes=list(range(12)), mesh_reads=11,
                     mesh_owners=11, mesh_uids=sorted(set(range(12)) - {4}))
                if r["step"] == "delete" else r for r in rows]
    check(animated, "animated")
    with pytest.raises(AssertionError):
        check([dict(only, copy_slots=[0]) if only["step"] == "delete" else only
               for only in animated], "animated")
    for shared in (True, False):
        count = 0 if shared else 12
        changed = [dict(row, mesh_reads=count, mesh_owners=count, copy_meshes=list(range(12)),
                        mesh_uids=list(range(count))) if row["step"] == "delete" else row
                   for row in rows]
        check(changed, "shared" if shared else "single")
        if shared:
            updated = {"OBJECT": {"updated": 524, "geometry": 12},
                       "MESH": {"updated": 12, "geometry": 12},
                       "COLLECTION": {"updated": 14}, "SCENE": {"updated": 1}}
            base = dict(reader_bases=524, clean=12)
            changed[4] = dict(changed[4], evaluated=551, base_counts=[base], updates=updated)
            changed[7] = dict(changed[7], evaluated=527, updates={"OBJECT": {"updated": 512}})
            check(changed, "shared")
            for index, limit in ((4, 551), (7, 527)):
                wrong = changed.copy()
                wrong[index] = dict(wrong[index], evaluated=limit + 1)
                with pytest.raises(AssertionError):
                    check(wrong, "shared")
            updated["MESH"]["geometry"] += 1
            with pytest.raises(AssertionError):
                check(changed, "shared")
            updated["MESH"]["geometry"] -= 1
        with pytest.raises(AssertionError):
            check([dict(changed[0], mesh_reads=12-count, mesh_owners=12-count), *changed[1:]],
                  "shared" if shared else "single")
        with pytest.raises(AssertionError):
            check([dict(changed[0], mesh_uids=[99] * count, mesh_reads=12), *changed[1:]],
                  "shared" if shared else "single")
    for key in ("animated_stacks", "sealed_shading", "probe_pinned", "pinned_blocks"):
        with pytest.raises(AssertionError):
            check([dict(row, **{key: 0}) for row in (rows if "pinned" in key else animated)],
                  "heavy" if "pinned" in key else "animated")
    for step, key, value in [("parent", "replaced", 0), ("link", "base_counts", []),
                             ("unlink", "mesh_reads", 1), ("delete", "added", 0),
                             ("duplicate", "removed", 0), ("parent", "batch", False)]:
        with pytest.raises(AssertionError):
            check([dict(row, **{key: value}) if row["step"] == step else row
                   for row in rows], "heavy")
    assert rows[0]["evaluated"] == 19
    for bad in (dict(graph=[]), dict(graph=[("full", "budget")]), dict(layers=["full"]),
                dict(reused=0), dict(reread=512), dict(verified=False), dict(evaluated=512),
                dict(encoded=False), dict(users=False),
                dict(base_counts=[{"reader_bases": 512, "clean": 0}])):
        with pytest.raises(AssertionError):
            check([dict(rows[0], **bad), *rows[1:]])
    with pytest.raises(AssertionError):
        parse("\n".join(lines[:-1]))


def test_update_union():
    summary = PROBE["update_summary"]([
        ("OBJECT", 11, "Owner", True, False, False),
        ("OBJECT", 11, "Owner", False, True, False),
        ("OBJECT", 12, "Other", False, False, True),
        ("MESH", 13, "Owner", True, False, False),
    ])
    assert summary["updates"]["OBJECT"] == dict(updated=2, geometry=1, transform=1, shading=1)
    assert summary["updated_ids"][1] == ["OBJECT", 11, "Owner", True, True, False]
    assert summary["updates"]["MESH"]["geometry"] == 1
