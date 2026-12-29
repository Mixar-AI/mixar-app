# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mixed memfile histories for undo_coverage_e2e. Run only in the generated document."""

import hashlib
import json
import random
import runpy
from pathlib import Path
from time import perf_counter_ns


KINDS = ("move", "delete1", "dup1", "delete200", "dup200", "newmat", "add",
         "edit_mesh", "collection", "rename", "units")


def schedule(seed):
    # The add has a discarded redo step between its endpoints, with no fresh selection push.
    for kind in ("dup200", "add"):
        yield "edit", kind
        for op in ("undo", "redo", "undo", "redo", "undo"):
            yield op, kind
    order = list(KINDS)
    random.Random(seed).shuffle(order)
    for kind in order:
        yield "edit", kind
    for op, kinds in (("undo", reversed(order)), ("redo", order), ("undo", reversed(order))):
        for kind in kinds:
            yield op, kind


def assert_work(row, count, settling=0):
    # At most Object + Mesh per touched object, plus fixed scene, collection,
    # material, selection and mode metadata. No term depends on fixture size.
    # A walk that recreates objects gives them new addresses, so the walk right
    # after it may verify that same set once more. "settling" is its size.
    count = max(count, settling)
    limit = 2 * count + 10
    types = row["read_types"]
    assert sum(types.values()) == row["last_reread"], row
    assert row["memfile"] and row["last_reread"] <= limit, (limit, row)
    # NewGroup is the only non-embedded collection touched by this replay.
    # Only newmat creates a material. Either can be the ID that moved last.
    allowed = {"OB": count + 4, "ME": count + 2, "SC": 1, "GR": 1, "MA": 1}
    assert all(n <= allowed.get(code, 0) for code, n in types.items()), (allowed, row)


def fingerprint(api):
    w = api.window()
    scene = w.scene
    objects = sorted((o.name, getattr(o.data, "name", ""), o.mode, tuple(o.location),
                      o.select_get(view_layer=w.view_layer), o.users) for o in scene.objects)
    # Both RNA vertices and Attribute.data request writable spans, detaching
    # every pinned position array. Read a private BMesh instead.
    import bmesh
    meshes = []
    for mesh in api.bpy.data.meshes:
        bm = bmesh.new(use_operators=False)
        try:
            bm.from_mesh(mesh)
            points = [tuple(p.co) for p in bm.verts]
            faces = [tuple(v.index for v in f.verts) for f in bm.faces]
        finally:
            bm.free()
        slots = [m.name if m else "" for m in mesh.materials]
        meshes.append((mesh.name, mesh.users, slots, points, faces))

    def members(c):
        return (c.name, sorted(o.name for o in c.objects), sorted(members(k) for k in c.children))
    data = (api.snapshot(), objects, sorted(meshes), members(scene.collection), scene.unit_settings.scale_length,
            getattr(w.view_layer.objects.active, "name", ""),
            sorted((m.name, m.users) for m in api.bpy.data.materials))
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def edit(api, kind):
    bpy, w = api.bpy, api.window()
    scene, layer = w.scene, w.view_layer
    subject = scene.objects.get("Subject") or scene.objects["Renamed"]
    if kind in ("delete1", "dup1", "delete200", "dup200", "edit_mesh"):
        extras = sorted((o for o in scene.objects if o.name.startswith("Extra")), key=lambda o: o.name)
        n = min(200, max(1, len(extras) - 1)) if kind.endswith("200") else 1
        chosen = extras[:n] if kind != "edit_mesh" else [subject]
        assert chosen
        for obj in layer.objects:
            if obj.select_get(view_layer=layer):
                obj.select_set(False, view_layer=layer)
        for obj in chosen:
            obj.select_set(True, view_layer=layer)
        layer.objects.active = chosen[0]
        if kind == "edit_mesh":
            api.operator(bpy.ops.object.mode_set, mode="EDIT")
            api.operator(bpy.ops.mesh.select_all, action="SELECT")
            api.operator(bpy.ops.transform.translate, value=(0, 0, 1))
            api.operator(bpy.ops.object.mode_set, mode="OBJECT")
        elif kind.startswith("dup"):
            api.operator(bpy.ops.object.duplicate, linked=False)
        else:
            api.operator(bpy.ops.object.delete)
        return len(chosen)
    if kind == "add":
        scene.collection.objects.link(bpy.data.objects.new("NewObject", bpy.data.meshes.new("NewMesh")))
    elif kind == "newmat":
        subject.data.materials.append(bpy.data.materials.new("NewMat"))
    elif kind == "collection":
        collection = bpy.data.collections.new("NewGroup")
        scene.collection.children.link(collection)
        collection.objects.link(subject)
    elif kind == "rename":
        subject.name = "Renamed"
    elif kind == "move":
        subject.location.x += 5
    elif kind == "units":
        scene.unit_settings.scale_length = 2
    else:
        raise AssertionError(kind)
    return 1


def replay(api, path, seed, rows, reference=None):
    assert api.bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {"FINISHED"}
    api.push("mixed baseline")
    counts = {}
    before = fingerprint(api)
    failures = []
    settling = 0
    for i, (op, kind) in enumerate(schedule(seed)):
        if op == "edit":
            counts[kind] = edit(api, kind)
            api.window().view_layer.update()
            start = perf_counter_ns()
            api.push(f"mixed {i} {kind}")
        else:
            start = perf_counter_ns()
            api.operator(getattr(api.bpy.ops.ed, op))
            api.window().view_layer.update()
        elapsed = (perf_counter_ns() - start) / 1e6
        after = fingerprint(api)
        history = api.history()
        row = dict(op=op, kind=kind, state=after, ms=round(elapsed, 2),
                   **{k: history[k] for k in ("name", "memfile", "translation_in_place",
                                              "last_reread", "last_reused", "declined",
                                              "live_batch", "read_types")})
        rows.append(row)
        print(f"UNDO_MIXED {i} {op} {kind} {elapsed:.1f}ms read={row['last_reread']} "
              f"{row['read_types']} batch={row['live_batch']} {row['declined']}", flush=True)
        assert before != after, ("no change", row)
        if reference is not None:
            assert (after, row["name"]) == (reference[i]["state"], reference[i]["name"]), (
                reference[i], row)
            if op != "edit":
                try:
                    assert_work(row, counts[kind], settling)
                except AssertionError as error:
                    failures.append((i, str(error)))
                settling = counts[kind]
        before = after
    assert not failures, failures


def assert_relocation_work(step, row):
    # Only the first undo can touch the deleted pairs. Every later edit is a
    # transform of Subject. One mesh may be verified again, never the set.
    count = 200 if step == 0 else 0
    assert_work(dict(row, kind="delete200" if not step else "move"), count)
    assert row["read_types"].get("ME", 0) <= count + 1, (step, row)
    assert row["read_types"].get("OB", 0) <= count + 2, (step, row)


def relocation_replay(api, path, rows, reference=None):
    """Remove the actual Mesh IDs too. An operator delete may leave orphans."""
    assert api.bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {"FINISHED"}
    data = api.bpy.data
    scene = api.window().scene
    victims = []
    for i in range(200):
        mesh = data.meshes["Triangle"].copy()
        if i % 2:
            mesh.materials.clear()
        obj = data.objects.new(f"SlotOwner{i:03}", mesh)
        scene.collection.objects.link(obj)
        victims.append((obj, mesh))
    api.window().view_layer.update()
    api.push("pairs baseline")
    for i in range(3):
        data.objects["Subject"].location.x += 1
        api.push(f"pairs move {i}")
    for obj, mesh in victims:
        data.objects.remove(obj, do_unlink=True)
        data.meshes.remove(mesh)
    api.window().view_layer.update()
    api.push("pairs removed")
    for step, direction in enumerate(["undo"] + (["undo"] * 3 + ["redo"] * 3) * 2):
        api.operator(getattr(api.bpy.ops.ed, direction))
        api.window().view_layer.update()
        history = api.history()
        row = {key: history[key] for key in ("name", "memfile", "last_reread", "read_types",
                                               "live_batch", "declined")}
        row.update(state=fingerprint(api), direction=direction)
        rows.append(row)
        print(f"UNDO_PAIRS {step} {direction} {row['name']} {row['read_types']}", flush=True)
        assert sum(o.name.startswith("SlotOwner") for o in api.window().scene.objects) == 200
        if reference is not None:
            expected = reference[step]
            assert (row["state"], row["name"]) == (expected["state"], expected["name"]), row
    if reference is not None:
        for step, row in enumerate(rows):
            assert_relocation_work(step, row)


def cloth_replay(api, path, rows, reference=None):
    """Isolate the cache from other inventory owners and check the reader boundary."""
    assert api.bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {"FINISHED"}
    data = api.bpy.data

    def cache():
        return data.objects["Extra000000"].modifiers["Fabric"].point_cache

    modifier = data.objects["Extra000000"].modifiers.new("Fabric", "CLOTH")
    modifier.show_viewport = modifier.show_render = False
    api.push("cloth baseline")
    end = cache().frame_end
    for edit_kind in ("move", "cache"):
        if edit_kind == "move":
            data.objects["Subject"].location.x += 1
        else:
            cache().frame_end = end + 1
        api.push("cloth " + edit_kind)
        for direction in ("undo", "redo"):
            api.operator(getattr(api.bpy.ops.ed, direction))
            api.window().view_layer.update()
            h = api.history()
            c = cache()
            assert c.frame_end == end + int(edit_kind == "cache" and direction == "redo")
            row = {k: h[k] for k in ("name", "translation_in_place", "live_batch", "declined",
                                      "read_types", "last_reread")}
            row["state"] = [fingerprint(api), c.frame_end, c.is_outdated, c.is_frame_skip]
            rows.append(row)
            print("UNDO_CLOTH", edit_kind, direction, row, flush=True)
            if reference is not None:
                assert row["state"] == reference[len(rows) - 1]["state"], row
                if edit_kind == "move":
                    assert row["translation_in_place"] and not row["last_reread"], row
                else:
                    assert row["live_batch"] and row["read_types"].get("OB") == 1, row
                    assert set(row["read_types"]) <= {"SC", "OB"}, row


def run(api, path, out, seed):
    env = runpy.run_path(str(Path(__file__).with_name("undo_reader_differential.py")))["environment"]
    results = {"seed": seed, "reader": [], "candidate": [],
               "pairs": {"reader": [], "candidate": []}, "cloth": {"reader": [], "candidate": []}}
    try:
        for key, flag in (("reader", "1"), ("candidate", "0")):
            with env(MIXAR_UNDO_REFERENCE=flag, MIXAR_UNDO_SERIAL=flag):
                for name, check in (("pairs", relocation_replay), ("cloth", cloth_replay)):
                    rows = results[name]
                    check(api, path, rows[key], rows["reader"] if flag == "0" else None)
                replay(api, path, seed, results[key], results["reader"] if flag == "0" else None)
    finally:
        (out / "sequences.json").write_text(json.dumps(results, indent=2))
    branch = runpy.run_path(str(Path(__file__).with_name("undo_branch_sequences.py")))
    branch["run"](api, path, out, seed, env)
