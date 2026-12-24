# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mode checkpoints, visible state and foreign pushes in the generated QA file."""

from contextlib import contextmanager
import json
import os
import random
from time import perf_counter_ns


def schedule(seed):
    rng = random.Random(seed)
    for foreign in (False, True):
        kinds = ["text", "image", "edit", "camera", "local"]
        if foreign:
            kinds.append("bevel")
        rng.shuffle(kinds)
        for kind in kinds:
            yield foreign, kind


def space(api):
    return next(a for a in api.window().screen.areas if a.type == 'VIEW_3D').spaces.active


@contextmanager
def editor(api, kind):
    w = api.window()
    area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
    area.type = kind
    try:
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with api.bpy.context.temp_override(window=w, screen=w.screen, area=area, region=region):
            yield area.spaces.active
    finally:
        if kind != 'VIEW_3D':
            area.type = 'VIEW_3D'


def select_only(api, ob):
    layer = api.window().view_layer
    layer.update()
    for item in layer.objects:
        if item.select_get(view_layer=layer):
            item.select_set(False, view_layer=layer)
    layer.objects.active = ob
    ob.select_set(True, view_layer=layer)
    layer.update()


def cube(api, name):
    mesh = api.bpy.data.meshes.new(name)
    vertices = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    mesh.from_pydata(vertices, [], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
                                   (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    mesh.update()
    ob = api.bpy.data.objects.new(name, mesh)
    api.window().scene.collection.objects.link(ob)
    return ob


def foreign_push(api, label):
    data = api.bpy.data
    data.objects["AgentOwner"].location.z += 1
    wm = data.window_managers[0]
    assert wm.mixar_undo_push(label, scene=data.scenes["AgentTab"])
    assert json.loads(wm.mixar_undo_history)["steps"][0]["tab_uid"] == data.scenes["AgentTab"].session_uid
    assert api.window().scene.name == "Main"


def walk(api, op, rows):
    api.operator(getattr(api.bpy.ops.ed, op))
    api.window().view_layer.update()
    history = api.history()
    data = api.bpy.data
    row = dict(op=op, step=history["name"], type=history["type"], state=api.snapshot(),
               camera=api.window().scene.camera.name, view=getattr(space(api).camera, "name", None),
               local=bool(space(api).local_view),
               agent=data.objects["AgentOwner"].location.z if "AgentOwner" in data.objects else None)
    rows.append(row)
    print(f"UNDO_BRANCH {op} {row['step']} {row['type']} batch={history['live_batch']} "
          f"in_place={history['translation_in_place']}", flush=True)
    return row


def mode_branch(api, kind, foreign, rows):
    data, ops = api.bpy.data, api.bpy.ops
    label = kind + str(int(foreign))
    ob = cube(api, label)
    select_only(api, ob)
    if kind == "text":
        data.texts.new(label)
    if kind == "image":
        image = data.images.new(label, width=8, height=8)
        mat = data.materials.new(label)
        mat.node_tree.nodes.new("ShaderNodeTexImage").image = image
        ob.data.materials.append(mat)
        assert len(image.pixels) == 256
    api.push(label + " baseline")
    if kind == "edit":
        data.objects.remove(ob, do_unlink=True)
    else:
        ob.location.x = 5
    api.push(label + " abandoned")
    walk(api, "undo", rows)
    assert data.objects[label].location.x == 0
    if not foreign and os.environ["MIXAR_UNDO_REFERENCE"] == "0":
        h = api.history()
        assert h["live_batch"] or h["translation_in_place"], h
    start = perf_counter_ns()
    if kind == "text":
        with editor(api, 'TEXT_EDITOR') as text:
            text.text = data.texts[label]
            assert ops.text.insert('EXEC_DEFAULT', True, text="typed") == {'FINISHED'}
    elif kind == "image":
        with editor(api, 'IMAGE_EDITOR') as view:
            view.image = data.images[label]
            assert ops.image.invert(invert_r=True) == {'FINISHED'}
    else:
        import bmesh
        select_only(api, data.objects[label])
        api.operator(ops.object.mode_set, mode='EDIT')
        mesh = data.objects[label].data
        bm = bmesh.from_edit_mesh(mesh)
        next(iter(bm.verts)).co.z = 4
        bmesh.update_edit_mesh(mesh)
        api.push(label + " script edit")
    elapsed = (perf_counter_ns() - start) / 1e6
    steps = json.loads(data.window_managers[0].mixar_undo_history)["steps"]
    assert steps[0]["type"] == {"edit": "EDIT_MESH", "text": "TEXT", "image": "IMAGE"}[kind], steps[:4]
    pre = next(s for s in steps if s["memfile"])
    assert pre["tab_uid"] == api.window().scene.session_uid
    assert pre["skip"] and pre["name"] == "MemFile Internal (pre)", steps[:4]
    print(f"UNDO_PRE {label} mode_ms={elapsed:.2f} step_bytes={pre['step_bytes']}", flush=True)
    if kind == "edit":
        api.operator(ops.object.mode_set, mode='OBJECT')
    if foreign:
        foreign_push(api, "other after " + label)
    previous = data.objects["Other"].location.y
    data.objects["Other"].location.y += 1
    api.push(label + " later")
    row = walk(api, "undo", rows)
    assert data.objects[label].location.x == 0 and data.objects["Other"].location.y == previous
    if kind == "edit":
        ob = data.objects[label]
        assert ob.mode == 'EDIT'
        row["z"] = max(v.co.z for v in bmesh.from_edit_mesh(ob.data).verts)
        assert row["z"] == 4
        api.operator(ops.object.mode_set, mode='OBJECT')
    elif kind == "image":
        row["red"] = data.images[label].pixels[0]
        assert row["type"] == "IMAGE" and row["red"] > .99
    else:
        row["text"] = data.texts[label].as_string()
        assert row["type"] == "TEXT" and row["text"] == "typed"


def viewport(api, kind, foreign, rows):
    data = api.bpy.data
    v = space(api)
    v.use_local_camera = False
    v.lock_camera = True
    api.window().scene.camera = data.objects["Camera"]
    v.camera = data.objects["Camera"]
    if kind == "local":
        only = cube(api, "LocalOnly")
        select_only(api, only)
        with editor(api, 'VIEW_3D'):
            assert api.bpy.ops.view3d.localview('EXEC_DEFAULT', False, frame_selected=False) == {'FINISHED'}
        assert space(api).local_view
    api.push(kind + " original")
    if kind == "camera":
        api.window().scene.camera = data.objects["Cam2"]
        space(api).camera = data.objects["Cam2"]
    else:
        data.objects.remove(only, do_unlink=True)
    api.push(kind + " changed")
    if foreign:
        foreign_push(api, "other after " + kind)
    for op in ("undo", "redo"):
        row = walk(api, op, rows)
        if kind == "camera":
            if not foreign and os.environ["MIXAR_UNDO_REFERENCE"] == "0":
                assert api.history()["live_batch"], api.history()
            assert row["camera"] == row["view"] == ("Camera" if op == "undo" else "Cam2"), row
        elif op == "redo":
            assert not row["local"], row


def bevel(api, rows):
    ob = cube(api, "Beveled")
    ob.modifiers.new("Width", "BEVEL").width = .05

    def geometry():
        layer = api.window().view_layer
        layer.update()
        evaluated = api.bpy.data.objects["Beveled"].evaluated_get(layer.depsgraph)
        return sorted(tuple(v.co) for v in evaluated.data.vertices)

    api.push("narrow")
    narrow = geometry()
    ob.modifiers["Width"].width = .3
    api.push("wide")
    wide = geometry()
    assert narrow != wide
    foreign_push(api, "agent after bevel")
    for op, expected in (("undo", narrow), ("redo", wide)):
        row = walk(api, op, rows)
        row["geometry"] = geometry()
        assert row["geometry"] == expected, (op, row["geometry"], expected)


def replay(api, path, seed, rows):
    data, ops = api.bpy.data, api.bpy.ops
    assert ops.wm.read_factory_settings(use_empty=True) == {'FINISHED'}
    assert ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {'FINISHED'}
    space(api).use_local_camera = False
    api.window().scene.collection.objects.link(data.objects.new("Cam2", data.cameras.new("Cam2")))
    for foreign, kind in schedule(seed):
        if foreign and "AgentTab" not in data.scenes:
            scene = data.scenes.new("AgentTab")
            scene.collection.objects.link(data.objects.new("AgentOwner", None))
            api.push("two tabs")
            foreign_push(api, "agent baseline")
        print(f"UNDO_BRANCH_CASE {kind} foreign={foreign}", flush=True)
        if kind in ("camera", "local"):
            viewport(api, kind, foreign, rows)
        elif kind == "bevel":
            bevel(api, rows)
        else:
            mode_branch(api, kind, foreign, rows)


def run(api, path, out, seed, environment):
    results = {"seed": seed, "reader": [], "candidate": []}
    try:
        for key, flag in (("reader", "1"), ("candidate", "0")):
            with environment(MIXAR_UNDO_REFERENCE=flag, MIXAR_UNDO_SERIAL=flag):
                replay(api, path, seed, results[key])
        assert results["candidate"] == results["reader"], "branch walks differ from reader"
    finally:
        (out / "branches.json").write_text(json.dumps(results, indent=2))
