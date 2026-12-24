# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Repeated reader walks with linked stacks. Run via graph_patch_e2e.py --walk."""

from collections import Counter, defaultdict
import os
from pathlib import Path
import random
import runpy
import statistics
import sys
import time


PRUNING = runpy.run_path(str(Path(__file__).with_name("graph_patch_pruning.py")))
EDITS = PRUNING["EDITS"] + (
    "add", "delete", "linked", "duplicate", "roof", "wrap", "array", "constraint",
    "driver", "skin", "key", "material", "rename", "physics", "residual",
)
HISTORY = ("undo", "redo", "undo", "redo", "undo")


def schedule(seed, steps):
    rng = random.Random(seed)
    edits = list(EDITS)
    rng.shuffle(edits)
    return edits + rng.choices(EDITS, k=steps)


def walks(seed, steps):
    rng = random.Random(seed + 1)
    for i, name in enumerate(schedule(seed, steps)):
        # Keep the five-operation control for every edit. Vary the depth
        # of repeated reader walks on the extra random samples.
        extra = rng.randrange(4) if i >= len(EDITS) else 0
        yield name, HISTORY + ("redo", "undo") * extra


def validate(lines, opt):
    # Count every update after setup, including any outside a timed operator.
    cases = Counter()
    reasons = Counter()
    times = defaultdict(list)
    active = False
    case = "-"
    failures = []
    for line in lines:
        if "reason=mismatch" in line or "result=mismatch" in line or "result=invalid" in line:
            failures.append(line)
        if line.startswith("PATCH_WALK_BEGIN"):
            active = True
        if not active:
            continue
        if line.startswith("PATCH_CASE "):
            case = line.split()[1]
        elif line.startswith("PATCH_TIME "):
            _, label, ms = line.split()
            assert case == label
            times["wall_" + label.split("_")[0]].append(float(ms))
            case = "-"
        elif line.startswith("MIXAR_DEG result="):
            row = dict(field.split("=", 1) for field in line.split()[1:])
            reasons[row["reason"]] += 1
            if row.get("seeded") != "1" or (opt.mode == "verify" and row.get("limit") != "verify"):
                failures.append((case, line))
            if row["result"] == "full":
                if case != "blocker" or row["reason"] != "property_links":
                    failures.append((case, line))
            elif row["result"] == "patch" and row["reason"] == "ok":
                cases[case] += 1
                for key in ("patch", "total", "capture", "residual", "compare", "retire", "restore",
                            "cow", "build", "finalize", "release", "sync"):
                    if key + "_ms" in row:
                        ms = float(row[key + "_ms"])
                        times[key].append(ms)
                        times[case.split("_")[0] + "_" + key].append(ms)
            else:
                failures.append((case, line))
    print("walk patches", sum(cases.values()), "full", sum(reasons.values()) - sum(cases.values()),
          "reasons", dict(reasons))
    for label, samples in sorted(times.items()):
        print(label, "ms median", round(statistics.median(samples), 3), "max", round(max(samples), 3))
    assert active and not failures, failures[:4]
    assert reasons["property_links"] == 2 and cases["recovery"] == 2
    edits = list(walks(opt.seed, opt.steps))
    for name, count in Counter(n for n, _ in edits).items():
        assert cases["edit_" + name] >= count, (name, cases)
    assert len(times["wall_undo"]) == sum(h.count("undo") for _, h in edits)
    assert len(times["wall_redo"]) == sum(h.count("redo") for _, h in edits)
    assert cases["undo_add"] and cases["redo_add"], "Reader never exercised relations"


def replay(bpy, opt):
    assert os.environ.get("MIXAR_PER_TAB_UNDO") == "1"
    ctx, ops = bpy.context, bpy.ops

    def update():
        ctx.view_layer.update()

    def obj(name):
        return bpy.data.objects[name]

    def new(name, data):
        ob = bpy.data.objects.new(name, data)
        ctx.scene.collection.objects.link(ob)
        return ob

    def mesh(name):
        data = bpy.data.meshes.new(name)
        data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        return new(name, data)

    def select(name):
        ops.object.select_all(action="DESELECT")
        obj(name).select_set(True)
        ctx.view_layer.objects.active = obj(name)

    def setup():
        for i in range(opt.objects):
            mesh("Spare%d" % i)
        a, b = mesh("AnchorA"), mesh("AnchorB")
        a.location.x, b.location.x = 2, 4
        roof = mesh("Roof")
        roof.modifiers.new("Smooth", "SUBSURF").levels = 1
        roof.modifiers.new("Wrap", "SHRINKWRAP").target = a
        for name in ("PathA", "PathB"):
            curve = bpy.data.curves.new(name, "CURVE")
            spline = curve.splines.new("POLY")
            spline.points.add(1)
            spline.points[0].co = (0, 0, 0, 1)
            spline.points[1].co = (4, 0, 0, 1)
            new(name, curve)
        array = mesh("Run").modifiers.new("Row", "ARRAY")
        array.fit_type = "FIT_CURVE"
        array.curve = obj("PathA")
        mesh("Follower").constraints.new("COPY_LOCATION").target = a
        driver = mesh("Driven").driver_add("location", 2).driver
        var = driver.variables.new()
        var.type = "SINGLE_PROP"
        var.targets[0].id = a
        var.targets[0].data_path = "location[0]"
        driver.expression = var.name
        assert ops.object.armature_add(enter_editmode=False) == {"FINISHED"}
        rig = ctx.view_layer.objects.active
        rig.name = "Skeleton"
        skin = mesh("Skin")
        skin.vertex_groups.new(name=rig.data.bones[0].name).add([0, 1, 2], 1.0, "REPLACE")
        skin.modifiers.new("Bones", "ARMATURE").object = rig
        # Keep a second two-modifier stack in the actual residual builder.
        # Its list allocations can change even when the local roof is untouched.
        body = mesh("Body")
        body.modifiers.new("Smooth", "SUBSURF").levels = 1
        body.modifiers.new("Wrap", "SHRINKWRAP").target = mesh("Ground")
        update()
        select("Body")
        assert ops.rigidbody.object_add(type="ACTIVE") == {"FINISHED"}
        body.rigid_body.mass = 1
        mesh("Face").shape_key_add(name="Basis")
        obj("Face").shape_key_add(name="Smile")
        update()
        PRUNING["install"](bpy, obj("Spare0"))
        select("Spare0")
        update()

    def variable():
        return obj("Driven").animation_data.drivers[0].driver.variables[0].targets[0]

    def state():
        roof = obj("Roof")
        dg = ctx.evaluated_depsgraph_get()
        evaluated = roof.evaluated_get(dg)
        assert evaluated.modifiers["Wrap"].target.original == roof.modifiers["Wrap"].target
        assert evaluated.modifiers["Smooth"].levels == roof.modifiers["Smooth"].levels
        assert obj("Driven").evaluated_get(dg).location.z == variable().id.location.x
        assert obj("Follower").evaluated_get(dg).matrix_world.translation.x == (
            obj("Follower").constraints[0].target.location.x)
        assert obj("Skin").evaluated_get(dg).modifiers["Bones"].object.original == obj("Skeleton")
        assert obj("Run").evaluated_get(dg).modifiers["Row"].curve.original == (
            obj("Run").modifiers["Row"].curve)
        user = bpy.data.objects.get("Property user")
        if user:
            ev = user.evaluated_get(dg)
            if user.animation_data:
                assert ev.matrix_world.translation.x == ctx.scene.frame_current
            if user.data == ctx.scene["lod"]:
                assert ev.data.vertices[0].co.x == 7
            if user.parent:
                assert ev.parent.original == ctx.scene["parent_input"]
            if user.instance_collection:
                assert ev.instance_collection.original == ctx.scene["instanced_input"]
            if user.material_slots:
                assert ev.material_slots[0].material.original == user.data.materials[0]
        body = obj("Body")
        assert body.evaluated_get(dg).modifiers["Smooth"].levels == body.modifiers["Smooth"].levels
        assert body.evaluated_get(dg).rigid_body.mass == body.rigid_body.mass
        return (body.rigid_body.mass, body.modifiers["Smooth"].levels,
                tuple(sorted(o.name for o in ctx.scene.objects)), roof.modifiers["Smooth"].levels,
                roof.modifiers["Wrap"].target.name, obj("Run").modifiers["Row"].curve.name,
                obj("Follower").constraints[0].target.name, variable().id.name,
                obj("Skin").modifiers["Bones"].use_bone_envelopes,
                len(obj("Face").data.shape_keys.key_blocks), len(roof.data.materials))

    def tag():
        roof = obj("Roof")
        roof.hide_viewport = True
        roof.hide_viewport = False

    def edit(name):
        roof = obj("Roof")
        if name in PRUNING["EDITS"]:
            kind = name.removeprefix("property_")
            user = new("Property user", None) if kind == "instance" else mesh("Property user")
            PRUNING["use"](bpy, kind, user)
        elif name == "add":
            mesh("Added")
        elif name == "delete":
            bpy.data.objects.remove(obj("Spare1"), do_unlink=True)
        elif name in {"linked", "duplicate"}:
            copy = roof.copy()
            if name == "duplicate":
                copy.data = roof.data.copy()
            ctx.scene.collection.objects.link(copy)
        elif name == "roof":
            roof.modifiers["Smooth"].levels = 2
        elif name == "wrap":
            roof.modifiers["Wrap"].target = obj("AnchorB")
        elif name == "array":
            obj("Run").modifiers["Row"].curve = obj("PathB")
        elif name == "constraint":
            obj("Follower").constraints[0].target = obj("AnchorB")
        elif name == "driver":
            variable().id = obj("AnchorB")
        elif name == "skin":
            arm = obj("Skin").modifiers["Bones"]
            arm.use_bone_envelopes = not arm.use_bone_envelopes
        elif name == "physics":
            obj("Body").rigid_body.mass = 3
            # The mass setter resets simulation caches without tagging the copy.
            obj("Body").update_tag(refresh={"OBJECT"})
        elif name == "residual":
            obj("Body").modifiers["Smooth"].levels = 2
        elif name == "key":
            obj("Face").shape_key_add(name="Blink")
        elif name == "material":
            roof.data.materials.append(bpy.data.materials.new("Roof paint"))
        elif name == "rename":
            obj("Spare2").name = "Renamed"
        tag()

    def measure(label, fn):
        print("PATCH_CASE", label, file=sys.stderr, flush=True)
        start = time.perf_counter()
        fn()
        update()
        print("PATCH_TIME", label, 1000 * (time.perf_counter() - start), file=sys.stderr, flush=True)
        return state()

    def blocker():
        if "linked" in ctx.scene:
            del ctx.scene["linked"]
        else:
            ctx.scene["linked"] = obj("AnchorA")
        tag()

    setup()
    tag()
    update()
    print("PATCH_WALK_BEGIN", file=sys.stderr, flush=True)
    for _ in range(2):
        measure("blocker", blocker)
        measure("recovery", tag)
    assert ops.ed.undo_push(message="Walk baseline") == {"FINISHED"}
    for name, directions in walks(opt.seed, opt.steps):
        before = state()
        after = measure("edit_" + name, lambda: edit(name))
        assert before != after, name
        assert ops.ed.undo_push(message=name) == {"FINISHED"}
        for direction in directions:
            def history():
                assert getattr(ops.ed, direction)() == {"FINISHED"}
            assert measure(direction + "_" + name, history) == (before if direction == "undo" else after)
    print("PATCH_DONE", opt.seed, flush=True)
    if opt.gui:
        ops.wm.quit_blender()
