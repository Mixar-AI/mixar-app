# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later


def check(rows, fixture, schedule, STEADY, CHANGED, GROUPS):
    if fixture == "heavy":
        assert any(row["pinned_blocks"] and row["probe_pinned"] for row in rows), rows[0]
    for i, ((direction, step), row) in enumerate(zip(schedule(), rows, strict=True)):
        assert (i, direction, step) == (row["press"], row["direction"], row["step"]), row
        assert row["result"] == "FINISHED" and row["verified"] and row["encoded"], row
        if row["reread"]:
            assert row["users"], row
        # Each duplicate has its own mesh. The original selection may change too.
        # All temporary collections and the scene root can also receive tags.
        budget = GROUPS + CHANGED * 3 + 6
        assert row["reused"] is not None and row["reused"] >= STEADY, row
        assert row["reread"] is not None and row["reread"] <= budget, row
        # The two-tab path must replay saved visibility requests. Stock
        # visits the scene, 524 objects, 14 collections and 12 meshes on
        # reveal. Hiding drops 12 objects and all 12 meshes from that set.
        visibility = fixture == "shared" and step == "visibility"
        limit = (551 if direction == "undo" else 527) if visibility else budget
        assert row["evaluated"] is not None and 0 < row["evaluated"] <= limit, row
        if "updates" in row:
            updates = row["updates"]
            assert updates, row
            if step in {"link", "unlink", "visibility"}:
                maximum = CHANGED if step == "visibility" and direction == "undo" else 0
                for kind in ("OBJECT", "MESH", "CURVE", "KEY"):
                    assert updates.get(kind, {}).get("geometry", 0) <= maximum, row
            if fixture == "dependencies":
                if step in {"link", "unlink"} or (step, direction) == ("delete", "redo"):
                    assert not row["tree_geometry_delta"], row
                    for kind in ("OBJECT", "MESH", "CURVE", "KEY"):
                        assert not updates.get(kind, {}).get("geometry", 0), row
                if (step, direction) == ("parent", "redo"):
                    # Stock also tags the originals. Bound the patch to the copies.
                    for kind in ("OBJECT", "MESH"):
                        assert updates.get(kind, {}).get("geometry", 0) <= CHANGED, row
                    assert updates.get("KEY", {}).get("geometry", 0) <= 1, row
                    if "copy_meshes" in row:
                        assert {uid for kind, uid, _, geom, *_ in row["updated_ids"]
                                if kind == "MESH" and geom} <= set(row["copy_meshes"]), row
                idle = {"Member0031", "Member0032", "Member0033", "Path"}
                assert not any(name in idle and geometry
                               for _, _, name, geometry, *_ in row["updated_ids"]), row
            if visibility:
                assert sum(v["updated"] for v in updates.values()) <= limit, row
        for base in row["base_counts"]:
            assert base["reader_bases"] - base["clean"] <= (STEADY + CHANGED if visibility else budget), row
        assert all(tuple(pair) == ("patch", "ok") for pair in row["graph"]), row
        if step != "visibility":
            assert row["graph"] and "patch" in row["layers"], row
            assert row["base_counts"], row
            if fixture == "animated":
                assert row["animated_stacks"] and row["sealed_shading"], row
            if fixture == "dependencies":
                assert row["stock_group_users"] >= 2, row
            if fixture == "heavy":
                assert row["batch"] and not row["declined"], row
        if step in {"link", "unlink"}:
            change = "added" if (step == "link") == (direction == "redo") else "removed"
            assert row[change] >= GROUPS, row
            for base in row["base_counts"]:
                assert base["retained"] >= STEADY and base["added"] == base["removed"] == 0, row
                assert base["clean"] >= base["retained"] - (2 if fixture == "animated" else 0), row
        if step == "parent":
            assert row["replaced"] >= CHANGED - 1, row
        adds = (step, direction) in {("duplicate", "redo"), ("delete", "undo")}
        if step in {"delete", "duplicate"}:
            assert row["added" if adds else "removed"] >= 2 * CHANGED, row
        if step != "visibility":
            assert row["counted_meshes"], row
        assert row["mesh_owners"] <= (CHANGED if step in {"delete", "duplicate"} else 0), row
        if step == "delete":
            # Object deletion leaves the mesh in Main. A single-scene walk
            # can reread the orphan in either direction. An unchanged shared
            # mesh kept by the authorship check needs no read at all.
            # A material still reached from the scene keeps its orphan
            # mesh in the tab via owner_map_claim_roots in both directions.
            expected = 0 if fixture == "shared" else CHANGED
            if fixture == "animated":
                slots = set(row["copy_slots"])
                assert len(slots) == 1 and slots < set(row["copy_meshes"]), row
                assert set(row["mesh_uids"]) == set(row["copy_meshes"]) - slots, row
                expected -= 1
            assert row["mesh_reads"] == row["mesh_owners"] == expected, row
        else:
            assert row["mesh_reads"] == (CHANGED if adds else 0), row
        if "copy_meshes" in row:
            assert len(set(row["mesh_uids"])) == row["mesh_owners"], row
            assert set(row["mesh_uids"]) <= set(row["copy_meshes"]), row
