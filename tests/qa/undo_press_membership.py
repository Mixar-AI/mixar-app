# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Structural edits and adjacent value presses for the differential replay."""

import json


def select(api, names):
    layer = api.window().view_layer
    for obj in layer.objects:
        obj.select_set(obj.name in names, view_layer=layer)
    layer.objects.active = layer.objects[names[0]]
    layer.update()


def edit(api, operator, **kwargs):
    # Each checkpoint has exactly one explicit push.
    w = api.window()
    with api.bpy.context.temp_override(window=w, screen=w.screen):
        assert operator("EXEC_DEFAULT", False, **kwargs) == {"FINISHED"}


def link_data(api, replay):
    bpy = api.bpy
    donor, victim = "Extra000042", "Extra000043"
    mesh = bpy.data.objects[donor].data
    mesh["source"] = donor
    for i in range(160):
        api.window().scene.collection.objects.link(bpy.data.objects.new(f"Spare{i}", mesh))
    api.window().view_layer.update()
    select(api, (donor, victim))
    api.push("Before link data")

    def read():
        ob = bpy.data.objects[victim]
        graph = api.window().view_layer.depsgraph
        evaluated = ob.evaluated_get(graph)
        assert evaluated.original == ob and evaluated.data.get("source") == ob.data.get("source")
        return ob.data.session_uid, ob.data == bpy.data.objects[donor].data, ob.data.get("source")

    before = read()
    edit(api, bpy.ops.object.make_links_data, type="OBDATA")
    api.push("Link object data")
    after = read()
    assert before[1:] == (False, None) and after[1:] == (True, donor)
    # Cross another topology update with the new data link still live.
    neighbor = bpy.data.objects.new("Neighbor", mesh.copy())
    api.window().scene.collection.objects.link(neighbor)
    api.window().view_layer.update()
    bpy.data.objects.remove(neighbor, do_unlink=True)
    api.window().view_layer.update()
    replay(["link_data"], [before, after], read)


def shared_burst(api, replay):
    bpy = api.bpy
    originals = ("Extra000030", "Extra000002", "Extra000003")
    copies = [name + ".001" for name in originals]
    select(api, originals)
    api.push("Shared burst baseline")

    def read():
        data = bpy.data
        assert api.window().scene.name == "Main"
        tabs = {}
        for scene in data.scenes:
            names = sorted(scene.objects.keys())
            assert sorted(scene.collection.all_objects.keys()) == names
            for layer in scene.view_layers:
                assert sorted(layer.objects.keys()) == names, (scene.name, layer.name)
            tabs[scene.name] = names
        assert len(tabs) == 5
        return dict(tabs=tabs, group=sorted(data.collections["Group"].objects.keys()),
                    objects=sorted((o.name, o.session_uid, o.parent.name if o.parent else None,
                                    getattr(o.data, "session_uid", None)) for o in data.objects),
                    meshes=sorted((m.name, m.session_uid, m.users) for m in data.meshes),
                    value=data.objects["Extra000021"].location.z)

    kinds, checkpoints = [], [read()]

    def save(kind):
        api.push("Shared burst " + kind)
        step = json.loads(bpy.data.window_managers[0].mixar_undo_history)["steps"][0]
        assert step["tab_uid"] == step["author_uid"] == api.window().scene.session_uid, step
        kinds.append(kind)
        checkpoints.append(read())

    def move():
        bpy.data.objects["Extra000021"].location.z += 1
        save("mixed_move")

    move()
    save("mixed_noop")
    assert checkpoints[-1] == checkpoints[-2]
    edit(api, bpy.ops.object.duplicate, linked=False)
    save("duplicate")
    baseline, doubled = checkpoints[-2:]
    assert doubled["group"] == sorted(baseline["group"] + copies[1:])
    for name, items in baseline["tabs"].items():
        added = copies if name == "Main" else copies[1:]
        assert doubled["tabs"][name] == sorted(items + added)
    assert len(doubled["meshes"]) == len(baseline["meshes"]) + len(copies)
    meshes = [bpy.data.objects[name].data.name for name in copies]
    assert api.window().view_layer.objects.active.name == copies[0]
    edit(api, bpy.ops.object.parent_set, type="OBJECT", keep_transform=True)
    save("parent")
    assert all(bpy.data.objects[name].parent.name == copies[0] for name in copies[1:])
    edit(api, bpy.ops.object.delete)
    # Include the orphan meshes in the same removal as their last users.
    for name in meshes:
        mesh = bpy.data.meshes.get(name)
        if mesh:
            assert not mesh.users
            bpy.data.meshes.remove(mesh)
    save("delete")
    assert checkpoints[-1] == baseline
    save("mixed_noop")
    assert checkpoints[-1] == baseline
    move()
    replay(kinds, checkpoints, read)
