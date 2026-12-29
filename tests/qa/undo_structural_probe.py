# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with python undo_structural_probe.py --binary PATH --file DOCUMENT.

Use --fixture single, shared, animated, dependencies or heavy instead of --file for the state oracle.
Each run launches a disposable process. No file is saved.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

STEPS = ("link", "visibility", "unlink", "duplicate", "parent", "delete")
STEADY = 512
CHANGED = 12
GROUPS = 20


def schedule():
    for lo in (0, 3):
        for direction, steps in (("undo", reversed(STEPS[lo:])), ("redo", STEPS[lo:])):
            for step in steps:
                yield direction, step


def counters(lines):
    text = "\n".join(lines)
    reads = re.findall(r"UNDO_PROFILE reused=(\d+) reread=(\d+)", text)
    evaluated = re.findall(r"MIXAR_DEG_EVAL evaluated_ids=(\d+)", text)

    def total(key, prefix):
        return sum(int(match[1]) for line in lines if line.startswith(prefix)
                   if (match := re.search(rf"\b{key}=(\d+)", line)))

    return dict(mesh_uids=[int(uid) for uid in re.findall(r"^UNDO_READ (\d+) ME", text, re.M)],
                mesh_owners=total("ME", "UNDO_PROFILE reused="),
                mesh_reads=total("decoded_meshes", "UNDO_PROFILE "),
                counted_meshes="UNDO_PROFILE decoded_meshes=" in text,
                directional_swaps=total("directional_swaps", "UNDO_PROFILE "),
                removed_owner_only=total("removed_owner_only", "UNDO_PROFILE "),
                direct_bytes=total("batch_direct_bytes", "UNDO_PROFILE "),
                direct_blocks=total("batch_direct_blocks", "UNDO_PROFILE "),
                history_index_hit=total("history_index_hit", "UNDO_PROFILE "),
                dense_schedules=text.count("MIXAR_DEG_EVAL scheduler=stock "),
                history_identical=total("history_identical", "UNDO_PROFILE "),
                tree_geometry_delta=total("tree_geometry_delta", "UNDO_PROFILE "),
                kept_groups=total("kept_groups", "UNDO_PROFILE "),
                retained_sync=total("retained_sync", "UNDO_PROFILE "),
                replay_pairs=total("sync_parameters", "UNDO_PROFILE "),
                saved_pending=total("saved_pending", "UNDO_PROFILE "),
                created_pending=total("created_pending", "UNDO_PROFILE "),
                created_full=total("created_full", "UNDO_PROFILE "),
                retained_key_pairs=total("retained_key_pairs", "UNDO_PROFILE "),
                retained_pending=total("retained_pending", "UNDO_PROFILE "),
                retained_geometry=total("retained_geometry", "UNDO_PROFILE "),
                swapped_geometry=total("swapped_geometry", "UNDO_PROFILE "),
                swapped_pending=total("swapped_pending", "UNDO_PROFILE "),
                mode_finished=total("mode_finished", "UNDO_PROFILE "),
                animated_stacks=total("animated_stacks", "MIXAR_DEG result="),
                stock_group_users=total("stock_group_users", "MIXAR_DEG result="),
                sealed_shading=total("sealed_shading", "MIXAR_DEG result="),
                fragment_hits=total("fragment_hits", "UNDO_PROFILE "),
                pinned_blocks=total("pinned_blocks", "UNDO_PROFILE "),
                pin_layout_miss=total("pin_layout_miss_bytes", "UNDO_PROFILE "),
                boundaries=[line for line in lines if line.startswith("MIXAR_DEG_BOUNDARY ")],
                graphs=[line for line in lines if line.startswith("MIXAR_DEG result=")],
                probe_pinned=total("probe_pinned_bytes", "UNDO_PROFILE "),
                reader_pinned=total("reader_pinned_bytes", "UNDO_PROFILE "),
                resources=[line for line in lines if line.startswith("UNDO_RESOURCE ")],
                swaps=[line for line in lines if line.startswith("UNDO_PROFILE swap_")],
                jobs=[line for line in lines if line.startswith("UNDO_PROFILE job_type=")],
                declined=[line for line in lines if line.startswith("UNDO_PROFILE batch_declined")],
                unit_added=total("unit_added", "MIXAR_DEG result="),
                unit_removed=total("unit_removed", "MIXAR_DEG result="),
                added=total("added", "MIXAR_DEG result="),
                removed=total("removed", "MIXAR_DEG result="),
                replaced=total("replaced", "MIXAR_DEG result="),
                reused=sum(int(a) for a, _ in reads) if reads else None,
                reread=sum(int(b) for _, b in reads) if reads else None,
                evaluated=sum(map(int, evaluated)) if evaluated else None,
                graph=re.findall(r"MIXAR_DEG result=(\w+) reason=(\w+)", text),
                layers=re.findall(r"MIXAR_DEG_EVAL layer=(\w+)", text),
                batch="UNDO_PROFILE batch_publish " in text,
                verified="MIXAR_DEG_EVAL stage=flush result=ok " in text,
                encoded=any("MIXAR_UNDO_ENCODE result=ok " in line and "probe=1" in line
                            for line in lines),
                users="UNDO_USERS errors=0" in text,
                base_counts=[dict((k, int(v)) for k, v in re.findall(r"(\w+)=(\d+)", line))
                             for line in lines if "MIXAR_DEG_EVAL reader_bases=" in line],
                removed_payload_bytes=sum(map(int, re.findall(r"removed_payload_bytes=(\d+)", text))))


def parse(stderr):
    rows = []
    lines = None
    for line in stderr.splitlines():
        if line.startswith("STRUCT_BEGIN "):
            assert lines is None
            lines = []
            token = int(line.split()[1])
            assert token == len(rows)
        elif line.startswith("STRUCT_END "):
            assert lines is not None
            row = json.loads(line.split(" ", 1)[1])
            assert token == row["press"]
            rows.append(dict(row, **counters(lines)))
            lines = None
        elif lines is not None:
            lines.append(line)
    assert lines is None and len(rows) == 18, stderr[-2000:]
    return rows


def check(rows, fixture="single"):
    import runpy
    verify = runpy.run_path(str(Path(__file__).with_name("undo_structural_checks.py")))["check"]
    verify(rows, fixture, schedule, STEADY, CHANGED, GROUPS)


def update_summary(events):
    # An ID can occur in several flushes. Union the flags before counting.
    ids = {}
    for kind, uid, name, geometry, transform, shading in events:
        flags = ids.setdefault((kind, uid, name), [False] * 3)
        flags[0] |= geometry
        flags[1] |= transform
        flags[2] |= shading
    totals = {}
    for (kind, _, _), flags in ids.items():
        row = totals.setdefault(kind, dict(updated=0, geometry=0, transform=0, shading=0))
        row["updated"] += 1
        for key, value in zip(("geometry", "transform", "shading"), flags):
            row[key] += int(value)
    return dict(updates=totals, updated_ids=[[*key, *ids[key]] for key in sorted(ids)])


def launch(binary, fixture=None, document=None, verify=False, trace=None, copies=300):
    env = dict(os.environ, MIXAR_PER_TAB_UNDO="1", MIXAR_UNDO_PROFILE="1",
               MIXAR_DEG_TRACE="1", MIXAR_DEG_EVAL_TRACE="1", PROBE_K=str(copies),
               STRUCT_FIXTURE=fixture or "")
    for key in ("MIXAR_UNDO_VERIFY", "MIXAR_UNDO_VERIFY_USERS", "MIXAR_DEG_EVAL_VERIFY",
                "MIXAR_DEG_VERIFY"):
        if verify:
            env[key] = "1"
        else:
            env.pop(key, None)
    command = [str(binary), "--factory-startup", "--disable-autoexec", "--offline-mode"]
    if fixture:
        env["MIXAR_UNDO_TRACE_IDS"] = "1"
        command.append("--background")
    else:
        command.extend(["--python-expr", "import bpy, sys; print('STRUCT_STARTUP', "
                        "[(s.session_uid, s.name) for s in bpy.data.scenes], "
                        "file=sys.stderr, flush=True)"])
        command.append(str(Path(document).resolve(strict=True)))
    command.extend(["--python-exit-code", "1", "--python", str(Path(__file__).resolve())])
    result = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace",
                            timeout=1200)
    if trace:
        Path(trace).write_text(result.stderr, encoding="utf-8")
    if result.returncode or "STRUCT_OK" not in result.stdout:
        raise RuntimeError(result.stderr[-3000:] + result.stdout[-1000:])
    rows = parse(result.stderr)
    for row in rows:
        print(json.dumps(row), flush=True)
    if verify:
        assert not re.search(r"(?:result|reason)=(?:mismatch|invalid)|UNDO_USERS errors=[1-9]|"
                             r"MIXAR_UNDO_ENCODE result=(?!ok\b)", result.stderr)
        if fixture:
            check(rows, fixture)
    return rows


def window():
    return next((w for w in bpy.context.window_manager.windows
                 if any(a.type == "VIEW_3D" for a in w.screen.areas)),
                bpy.data.window_managers[0].windows[0])


def ctx():
    w = window()
    if bpy.app.background:
        return bpy.context.temp_override(window=w, screen=w.screen)
    area = next(a for a in w.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    return bpy.context.temp_override(window=w, area=area, region=region)


def push(label):
    with ctx():
        assert bpy.ops.ed.undo_push(message=label) == {"FINISHED"}


def fixture_scene(shape):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = window().scene
    scene.world = bpy.data.worlds.new("Sky")
    scene["world_link"] = scene.world
    scene["property_sky"] = bpy.data.worlds.new("Property target")
    work = bpy.data.collections.new("Editable")
    scene.collection.children.link(work)
    if shape == "shared":
        other = bpy.data.scenes.new("Observer")
        other.collection.children.link(work)
    mesh = bpy.data.meshes.new("Triangle")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.update()
    for i in range(STEADY + CHANGED):
        ob = bpy.data.objects.new(f"Member{i:04d}", mesh.copy())
        ob.location.x = i
        (work if i < CHANGED else scene.collection).objects.link(ob)
    bpy.data.meshes.remove(mesh)
    if shape == "animated":
        # One action travels with its owner. The other never enters the edit.
        for i in (1, STEADY):
            ob = bpy.data.objects[f"Member{i:04d}"]
            for frame, hidden in ((1, False), (10, True)):
                ob.hide_viewport = hidden
                assert ob.keyframe_insert("hide_viewport", frame=frame)
        # Reach the same material through both the flat and stock builders.
        owner = bpy.data.objects[f"Member{STEADY:04d}"]
        material = bpy.data.materials.new("SharedShader")
        material.use_nodes = True
        for user in (bpy.data.objects["Member0000"], owner):
            user.data.materials.append(material)
        mod = owner.modifiers.new("Animated", "SUBSURF")
        for frame, visible in ((1, True), (10, False)):
            mod.show_viewport = visible
            assert mod.keyframe_insert("show_viewport", frame=frame)
        # Local modifier dependencies must travel with the duplicate.
        bpy.data.objects["Member0002"].modifiers.new("Local", "DISPLACE")
        scene.frame_set(1)
        root = bpy.data.objects.new("WorkspaceRoot", None)
        camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
        camera.parent = root
        scene.collection.objects.link(root)
        scene.collection.objects.link(camera)
        scene.camera = camera
    if shape == "dependencies":
        group = bpy.data.node_groups.new("PassThrough", "GeometryNodeTree")
        for side in ("INPUT", "OUTPUT"):
            group.interface.new_socket(name="Geometry", in_out=side, socket_type="NodeSocketGeometry")
        source = group.nodes.new("NodeGroupInput")
        sink = group.nodes.new("NodeGroupOutput")
        inner = group.copy()
        inner.name = "NestedPass"
        inner.links.new(inner.nodes.get(source.name).outputs[0], inner.nodes.get(sink.name).inputs[0])
        node = group.nodes.new("GeometryNodeGroup")
        node.node_tree = inner
        group.links.new(source.outputs[0], node.inputs[0])
        group.links.new(node.outputs[0], sink.inputs[0])
        for i in (3, 31, 32, 33):
            owner = bpy.data.objects[f"Member{i:04d}"]
            owner.modifiers.new("Pass", "NODES").node_group = group
            owner.shape_key_add(name="Basis")
            key = owner.shape_key_add(name="Lift")
            key.data[0].co.z = 2
            key.value = 0.25
        bpy.data.objects["Member0032"].hide_viewport = True
        actor = bpy.data.objects["Member0033"]
        for frame, hidden in ((1, False), (10, True)):
            actor.hide_viewport = hidden
            assert actor.keyframe_insert("hide_viewport", frame=frame)
        path = bpy.data.curves.new("Path", "CURVE")
        path.splines.new("POLY").points.add(2)
        scene.collection.objects.link(bpy.data.objects.new("Path", path))
        scene.frame_set(1)
    if shape == "heavy":
        # Shared arrays in distinct, untouched IDs beside the editable set.
        data = bpy.data.meshes.new("Pinned")
        data.vertices.add(1024 * 1024)
        data.vertices[-1].co.x = 29
        data.update()
        for i in range(3):
            ob = bpy.data.objects.new(f"Heavy{i}", data.copy() if i else data)
            scene.collection.objects.link(ob)
        scene.view_layers.new("Secondary")
    vl = window().view_layer
    vl.update()
    for i in range(CHANGED):
        bpy.data.objects[f"Member{i:04d}"].select_set(True, view_layer=vl)
    vl.objects.active = bpy.data.objects["Member0000"]
    vl.update()
    push("initial")
    push("baseline")


def state():
    def name(item):
        return item.name if item else None

    def members(items):
        return sorted(obj.name for obj in items)

    w = window()
    w.view_layer.update()
    with ctx():
        graph = bpy.context.evaluated_depsgraph_get()
    return (
        sorted((o.name, name(o.data), name(o.parent), o.hide_viewport, o.hide_render,
                o.hide_get(view_layer=w.view_layer), o.select_get(view_layer=w.view_layer))
               for o in w.scene.objects),
        sorted((s.name, members(s.objects), members(s.collection.children),
                [members(layer.objects) for layer in s.view_layers]) for s in bpy.data.scenes),
        sorted((c.name, members(c.objects), members(c.children)) for c in bpy.data.collections),
        sorted((o.name, name(o.parent), tuple(o.matrix_world.translation)) for o in graph.objects),
        sorted((o.name, tuple((m.name, m.show_viewport) for m in o.modifiers))
               for o in graph.objects if o.modifiers),
        sorted((mesh.name, mesh.session_uid, len(mesh.vertices)) for mesh in bpy.data.meshes),
        sorted((o.name, name(o.data.shape_keys), o.data.shape_keys.key_blocks["Lift"].value,
                name(o.modifiers["Pass"].node_group))
               for o in w.scene.objects if "Pass" in o.modifiers and o.type == "MESH"),
        sorted((o.name, o.data.vertices[0].co.z)
               for o in graph.objects if "Pass" in o.modifiers and o.type == "MESH"),
        sorted((o.name, name(o.animation_data.action), o.animation_data.action_slot_handle)
               for o in w.scene.objects if o.animation_data),
        name(w.view_layer.objects.active), w.scene["world_link"].name, w.scene["property_sky"].name,
    )


def run():
    shape = os.environ["STRUCT_FIXTURE"]
    if shape:
        fixture_scene(shape)
    prefs = bpy.context.preferences
    prefs.edit.undo_steps, prefs.edit.undo_memory_limit = 64, 0
    prefs.filepaths.use_auto_save_temporary_files = False
    initial = len(bpy.data.objects)
    states = [state()] if shape else []

    def checkpoint(step):
        if shape:
            states.append(state())
        if shape or step in STEPS[:3]:
            push(step)

    scene = window().scene
    print("STRUCT_DOCUMENT", scene.session_uid,
          [(s.session_uid, s.name) for s in bpy.data.scenes], file=sys.stderr, flush=True)
    objects = list(scene.objects)[:3000]
    groups = []
    for i in range(GROUPS):
        group = bpy.data.collections.new(f"QA_C{i:02d}")
        (groups[-1] if i % 4 else scene.collection).children.link(group)
        groups.append(group)
    for i, ob in enumerate(objects):
        groups[i % GROUPS].objects.link(ob)
    checkpoint("link")
    vl = window().view_layer
    if shape:
        # Leave directional tags on steady objects without a net change.
        for ob in objects:
            if not ob.animation_data:
                ob.hide_viewport = not ob.hide_viewport
                ob.hide_viewport = not ob.hide_viewport
        # A real visibility delta in addition to the even flips in document mode.
        for i in range(CHANGED, 2 * CHANGED):
            ob = bpy.data.objects[f"Member{i:04d}"]
            ob.hide_render = True
            ob.hide_set(True, view_layer=vl)
            ob.hide_viewport = True
    else:
        for _ in range(4):
            for ob in objects:
                ob.hide_viewport = not ob.hide_viewport
            bpy.context.evaluated_depsgraph_get().update()
        for _ in range(2):
            for ob in objects:
                ob.hide_set(not ob.hide_get(view_layer=vl), view_layer=vl)
            for ob in objects:
                ob.hide_render = not ob.hide_render
    checkpoint("visibility")
    bpy.context.evaluated_depsgraph_get().update()
    for group in reversed(groups):
        for ob in list(group.objects):
            group.objects.unlink(ob)
    for group in reversed(groups):
        bpy.data.collections.remove(group)
    checkpoint("unlink")

    def edit(op, **kwargs):
        with ctx():
            assert op("EXEC_DEFAULT", not shape, **kwargs) == {"FINISHED"}

    if not shape:
        if bpy.context.mode != "OBJECT":
            edit(bpy.ops.object.mode_set, mode="OBJECT")
        with ctx():
            result = bpy.ops.object.select_all("EXEC_DEFAULT", True, action="DESELECT")
            assert result in ({"FINISHED"}, {"CANCELLED"})
        visible = [o for o in scene.objects if o.type == "MESH" and o.visible_get(view_layer=vl)]
        for ob in visible[:int(os.environ["PROBE_K"])]:
            ob.select_set(True, view_layer=vl)
        vl.objects.active = visible[0]
    if shape:
        original_meshes = {m.session_uid for m in bpy.data.meshes}
    edit(bpy.ops.object.duplicate, linked=False)
    if shape:
        copy_slots = sorted(o.data.session_uid for o in scene.objects
                            if o.type == "MESH" and o.data.session_uid not in original_meshes
                            and o.data.materials)
        copy_meshes = sorted({m.session_uid for m in bpy.data.meshes} - original_meshes)
        assert len(copy_meshes) == CHANGED
        assert len(bpy.data.objects) == initial + CHANGED
        if shape == "shared":
            assert len(bpy.data.scenes["Observer"].objects) == 2 * CHANGED
    checkpoint("duplicate")
    edit(bpy.ops.object.parent_set, type="OBJECT", keep_transform=True)
    if shape:
        assert sum(o.parent is not None for o in scene.objects if o.type == "MESH") == CHANGED - 1
    checkpoint("parent")
    edit(bpy.ops.object.delete)
    if shape:
        assert sorted(m.session_uid for m in bpy.data.meshes if not m.users) == copy_meshes
    checkpoint("delete")

    def observer_selection():
        if shape != "shared":
            return {}
        return {(layer.name, ob.session_uid): ob.select_get(view_layer=layer)
                for layer in bpy.data.scenes["Observer"].view_layers for ob in layer.objects}

    events = []

    def collect(_scene, graph):
        for update in graph.updates:
            owner = update.id.original
            events.append((owner.id_type, owner.session_uid, owner.name_full,
                           update.is_updated_geometry, update.is_updated_transform,
                           update.is_updated_shading))

    index = len(STEPS)
    for i, (direction, step) in enumerate(schedule()):
        before = observer_selection()
        with ctx():
            op = getattr(bpy.ops.ed, direction)
            assert op.poll(), (i, step)
            print("STRUCT_BEGIN", i, file=sys.stderr, flush=True)
            events.clear()
            handlers = bpy.app.handlers.depsgraph_update_post
            handlers.append(collect)
            try:
                start = time.perf_counter()
                result = op()
                ms = (time.perf_counter() - start) * 1000
                if shape:
                    window().view_layer.update()
            finally:
                handlers.remove(collect)
            row = dict(press=i, direction=direction, step=step, ms=round(ms, 2),
                       result=sorted(result)[0], objects=len(bpy.data.objects),
                       scene_uid=window().scene.session_uid, **update_summary(events))
            if shape:
                row["copy_meshes"] = copy_meshes
                row["copy_slots"] = copy_slots
            print("STRUCT_END", json.dumps(row), file=sys.stderr, flush=True)
            assert result == {"FINISHED"}, row
        index += 1 if direction == "redo" else -1
        if shape:
            assert state() == states[index], row
            after = observer_selection()
            assert all(before[k] == after[k] for k in before.keys() & after.keys()), row
    assert len(bpy.data.objects) == initial
    print("STRUCT_OK", flush=True)


def timed_run():
    try:
        run()
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
    os._exit(0)


if __name__ == "__main__":
    if "STRUCT_FIXTURE" in os.environ:
        import bpy
        if bpy.app.background:
            run()
        else:
            bpy.app.timers.register(timed_run, first_interval=4)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--binary", required=True)
        args = parser.add_mutually_exclusive_group(required=True)
        args.add_argument("--fixture", choices=("single", "shared", "animated", "heavy", "dependencies"))
        args.add_argument("--file", dest="document")
        parser.add_argument("--trace")
        parser.add_argument("--copies", type=int, default=300)
        parser.add_argument("--verify", action="store_true")
        launch(**vars(parser.parse_args()))
