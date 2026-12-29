# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-press state and work oracle for undo_coverage_e2e.py --presses."""

import json
from pathlib import Path
import runpy
import sys


def reopen(api, path):
    ops = api.bpy.ops.wm
    assert ops.read_factory_settings(use_empty=True) == {'FINISHED'}
    assert ops.open_mainfile(filepath=str(path), load_ui=False) == {'FINISHED'}
    api.show(api.bpy.data.scenes["Main"])


def owners(api):
    data = api.bpy.data
    return (api.window().scene, data.materials["Paint"], data.materials["Second"],
            data.materials["Third"], data.objects["Extra000021"], data.objects["Lamp"],
            data.objects["Lamp"].data)


def replace_private_data(api):
    # Recreate the nested group and array while keeping their payloads identical.
    for owner in owners(api):
        owner["private_group"] = {"values": [3, 5, 7], "meta": {"label": "same" * 96}}
        owner["strength"] = 2.0
        owner.id_properties_ui("strength").update(description="Amount", default=1.5)
    api.window().scene["previous_camera"] = api.bpy.data.objects["Extra000020"]


def private_state(api):
    scene = api.window().scene
    return (scene["previous_camera"].name_full,
            tuple((v.name, v.file_suffix, v.use) for v in scene.render.views),
            tuple((tuple(o["private_group"]["values"]), o["private_group"]["meta"]["label"],
                   o["strength"], o.id_properties_ui("strength").as_dict()) for o in owners(api)))


def packed_fixture(data, library):
    trees = set()
    for i in range(5):
        tree = data.node_groups.new(f"Packed {i}", "CompositorNodeTree")
        panel = tree.interface.new_panel("Inputs")
        tree.interface.new_socket(name="Factor", in_out='INPUT', socket_type='NodeSocketFloat',
                                  parent=panel)
        tree.nodes.new("NodeGroupInput")
        tree.nodes.new("NodeGroupOutput")
        tree["meta"] = {"source": "archive", "index": i}
        trees.add(tree)
    names = sorted(t.name for t in trees)
    mesh = data.meshes["Triangle"].copy()
    mesh.name = "Appended mesh"
    mesh.materials.clear()
    surface = data.materials.new("Appended")
    mesh.materials.append(surface)
    data.libraries.write(str(library), trees | {mesh})
    data.meshes.remove(mesh)
    data.materials.remove(surface)
    for tree in trees:
        data.node_groups.remove(tree)
    with data.libraries.load(str(library), link=False) as (_, appended):
        appended.meshes = ["Appended mesh"]
        appended.materials = ["Appended"]
    data.objects["Extra000024"].data = appended.meshes[0]
    with data.libraries.load(str(library), link=True, relative=True, pack=True) as (_, loaded):
        loaded.node_groups = names
    for i, tree in enumerate(loaded.node_groups):
        data.objects["Extra000025"][f"linked_{i}"] = tree


def packed_state(data):
    result = []
    for i in range(5):
        tree = data.objects["Extra000025"][f"linked_{i}"]
        lib = tree.library
        assert lib and lib.is_archive and lib.archive_parent_library
        assert tree.name == f"Packed {i}" and tree.bl_idname == "CompositorNodeTree"
        result.append((tree.name, tree.users, tree["meta"]["index"], tree["meta"]["source"],
                       lib.filepath, lib.archive_parent_library.filepath,
                       tuple(item.name for item in tree.interface.items_tree)))
    mesh = data.objects["Extra000024"].data
    assert mesh.name == "Appended mesh" and mesh.materials[0].name == "Appended"
    assert mesh.library_weak_reference and mesh.materials[0].library_weak_reference
    assert all(not obj.override_library for obj in data.objects)
    return result


def fixture(api, path, shape):
    reopen(api, path)
    bpy = api.bpy
    data, scene = bpy.data, api.window().scene
    data.objects["Extra000025"].data.materials.append(data.materials.new("Third"))
    replace_private_data(api)
    data.objects["Extra000022"]["settings"] = {"amount": 1.0}
    if shape in {"shared", "linked"}:
        scene.view_layers.new("Other layer")
    if shape == "shared":
        other = scene.view_layers["Other layer"]
        other.update()
        for i in range(40, 104):
            data.objects[f"Extra{i:06}"].hide_set(True, view_layer=other)
    if shape == "packed":
        packed_fixture(data, path.with_name("nodes.blend"))
    if shape == "shared":
        scene.render.views_format = 'MULTIVIEW'
        scene.render.views.new("Custom").file_suffix = "_custom"
        group = data.collections["Group"]
        for i in range(12):
            obj = data.objects[f"Extra{i:06}"]
            group.objects.link(obj)
            scene.collection.objects.unlink(obj)
        data.objects["Extra000000"].data.materials.append(data.materials["Paint"])
        for i in range(4):
            other = data.scenes.new(f"Alternate {i}")
            other.collection.children.link(group)
            other.collection.objects.link(data.objects.new(f"Private {i}", None))
    if shape.startswith("linked"):
        library = path.with_name("source.blend")
        mesh = data.meshes["Triangle"].copy()
        mesh.materials.clear()
        sources = {data.objects.new(f"Source {i}", mesh) for i in range(3)}
        names = sorted(obj.name for obj in sources)
        surface = data.materials.new("Appended")
        data.libraries.write(str(library), sources | {surface})
        data.materials.remove(surface)
        for obj in sources:
            data.objects.remove(obj)
        data.meshes.remove(mesh)
        with data.libraries.load(str(library), link=False) as (_, appended):
            appended.materials = ["Appended"]
        data.objects["Extra000021"].data.materials.append(appended.materials[0])
        with data.libraries.load(str(library), link=True, relative=True) as (_, loaded):
            loaded.objects = names
        for obj in loaded.objects:
            scene.collection.objects.link(obj)
        assert loaded.objects[0].override_create(remap_local_usages=True)
        if shape == "linked_single":
            assert bpy.ops.file.pack_libraries() == {'FINISHED'}
            assert any(lib.packed_file for lib in data.libraries)
        assert data.objects["Extra000040"].keyframe_insert(data_path="location", index=0)
        pair = [data.objects.new(f"Driven {i}", None) for i in range(2)]
        for obj in pair:
            scene.collection.objects.link(obj)
        for obj, target in zip(pair, reversed(pair)):
            driver = obj.driver_add("location", 1).driver
            driver.type = 'AVERAGE'
            var = driver.variables.new()
            var.type = 'TRANSFORMS'
            slot = var.targets[0]
            slot.id = target
            slot.transform_type = 'LOC_Y'
            slot.transform_space = 'WORLD_SPACE'
    api.window().view_layer.update()
    fixture_path = path.with_name(shape + ".mixar")
    assert bpy.ops.wm.save_as_mainfile(filepath=str(fixture_path), check_existing=False,
                                       thumbnail=False) == {'FINISHED'}
    return fixture_path


def sockets(data):
    for name in ("Paint", "Second", "Third"):
        tree = data.materials[name].node_tree
        yield next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED').inputs['Roughness']


def state(api):
    data = api.bpy.data
    w = api.window()
    graph = w.view_layer.depsgraph

    def key(obj):
        return obj.name_full if obj else ""

    def row(obj):
        ref = obj.override_library
        drivers = obj.animation_data.drivers if obj.animation_data else ()
        return (key(obj), key(obj.library), key(ref.reference) if ref else "", key(obj.data),
                obj.users, tuple(obj.location), obj.show_name,
                tuple(tuple(r) for r in obj.matrix_world),
                tuple((f.data_path, f.array_index, f.driver.type,
                       tuple(key(v.targets[0].id) for v in f.driver.variables)) for f in drivers))

    result = api.snapshot()
    result.update(
        objects=sorted(row(obj) for obj in data.objects),
        private=private_state(api),
        packed=packed_state(data) if "linked_0" in data.objects["Extra000025"] else [],
        weak=sorted((m.name, m.library_weak_reference.filepath, m.library_weak_reference.id_name)
                    for m in (*data.materials, *data.meshes) if m.library_weak_reference),
        libraries=sorted((lib.filepath, bool(lib.packed_file)) for lib in data.libraries),
        evaluated_selection=(key(graph.view_layer_eval.objects.active),
                             sorted(key(o) for o in graph.view_layer_eval.objects.selected)),
        material_values=tuple(s.default_value for s in sockets(data)),
        actions=sorted((key(a), a.users, tuple(slot.identifier for slot in a.slots))
                       for a in data.actions),
        evaluated_objects=sorted((key(o), tuple(tuple(r) for r in o.evaluated_get(graph).matrix_world))
                                 for o in w.view_layer.objects),
        tabs=sorted((s.name, sorted(key(o) for o in s.objects),
                     [(layer.name, key(layer.objects.active),
                       sorted(key(o) for o in layer.objects if o.select_get(view_layer=layer)))
                      for layer in s.view_layers]) for s in data.scenes),
        groups=sorted((key(c), sorted(key(o) for o in c.objects)) for c in data.collections),
        mesh_users=sorted((key(m), m.users, tuple(key(slot) for slot in m.materials))
                          for m in data.meshes),
        context=(w.scene.name, w.view_layer.name),
    )
    return result


def graph_work(api, watch=False):
    w = api.window()
    with api.bpy.context.temp_override(window=w, screen=w.screen):
        wm = api.bpy.context.window_manager
        if watch:
            wm.mixar_graph_watch()
        return (json.loads(wm.mixar_graph_counts)[1], int(wm.mixar_graph_fallback.split()[0]))


def walk(api, shape, candidate):
    bpy = api.bpy
    if shape.startswith("linked"):
        assert bpy.data.libraries and any(o.override_library for o in bpy.data.objects)
        assert bpy.data.materials["Appended"].library_weak_reference
        if shape == "linked_single":
            assert any(lib.packed_file for lib in bpy.data.libraries)
        assert all(bpy.data.objects[f"Driven {i}"].animation_data.drivers for i in range(2))
    packed = packed_state(bpy.data) if shape == "packed" else []
    if shape == "shared":
        views = api.window().scene.render.views
        assert len(views) >= 3 and views["Custom"].file_suffix == "_custom"
        assert len(bpy.data.objects["Extra000000"].users_scene) == 5
    multiple = shape in {"shared", "linked"}
    assert len(api.window().scene.view_layers) == (2 if multiple else 1)
    if multiple:
        # A broadcast can leave entry tags queued on a resident, undisplayed graph.
        api.window().scene.view_layers["Other layer"].update()
        api.window().view_layer.update()
    # Command-line replays can run before the deferred UI registration timer.
    if shape == "shared" and not hasattr(bpy.types.Scene, "mixie_chat_messages"):
        from mixar.modules.space_mixie_chat.ui.properties import chat_props
        chat_props.register()
    if shape == "shared":
        message = api.window().scene.mixie_chat_messages.add()
        message.content = "Keep the transcript"
        message.attachments.add().display_name = "Reference"
        del message

    def transcript():
        if shape == "shared":
            msg = api.window().scene.mixie_chat_messages[-1]
            return (msg.content, msg.attachments[0].display_name,
                    msg.is_property_set("loader_rotate_ms"),
                    msg.attachments[0].is_property_set("image_path"))

    chat = transcript()
    api.push("initial state")
    api.push("stable baseline")
    rows, work = [], []
    private = private_state(api)

    def unpushed(_scene):
        # An array element assignment bypasses the operator and push boundaries.
        api.bpy.data.objects["Lamp"].data["private_group"]["values"][1] = 99
        invoked.append(api.window().scene.name)

    invoked = []

    def push_edit(label, redraw=True):
        if bpy.app.background:
            api.operator(bpy.ops.ed.undo_push, message=label)
            if redraw:
                api.window().view_layer.update()
            return
        window = api.window()
        area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(window=window, area=area, region=region):
            assert bpy.ops.ed.undo_push(message=label) == {'FINISHED'}
            if redraw:
                assert bpy.ops.wm.redraw_timer(type='DRAW', iterations=1) == {'FINISHED'}

    def values():
        return (tuple(s.default_value for s in sockets(bpy.data)),
                tuple(tuple(bpy.data.objects[f"Extra{i:06}"].location) for i in range(32)),
                bpy.data.objects["Extra000031"].show_name,
                getattr(api.window().view_layer.objects.active, "name", None),
                bpy.data.objects["Extra000022"]["settings"]["amount"],
                api.window().scene.render.film_transparent)

    def replay(kinds, checkpoints, read=values, redo_count=None):
        steps = range(len(checkpoints) - 1)
        if isinstance(kinds, str):
            kinds = [kinds] * len(steps)
        assert len(kinds) == len(steps)
        for op, indices in (("undo", reversed(steps)), ("redo", steps[:redo_count])):
            for i in indices:
                kind, target = kinds[i], checkpoints[i + (op == "redo")]
                token = f"{shape}.{kind}.{op}.{len(rows)}"
                if multiple and kind == "fresh":
                    api.window().scene.view_layers["Other layer"].update()
                    api.window().view_layer.update()
                if candidate and kind in {"reader", "duplicate", "parent", "delete"}:
                    bindings = [(layer.name, layer.as_pointer()) for layer in api.window().scene.view_layers]
                    displayed = api.window().view_layer.as_pointer()
                if candidate:
                    passes, builds = graph_work(api, watch=True)
                    print("PRESS_BEGIN", token, file=sys.stderr, flush=True)
                handlers = getattr(bpy.app.handlers, op + "_pre")
                if kind == "fresh":
                    invoked.clear()
                    handlers.append(unpushed)
                try:
                    api.operator(getattr(bpy.ops.ed, op))
                finally:
                    if kind == "fresh":
                        handlers.remove(unpushed)
                        assert invoked == ["Main"], (token, invoked)
                api.window().view_layer.update()
                counts = {}
                if candidate:
                    end_passes, end_builds = graph_work(api)
                    counts = dict(relations=end_passes - passes, fallbacks=end_builds - builds)
                    print("PRESS_END", token, file=sys.stderr, flush=True)
                if candidate and kind in {"reader", "duplicate", "parent", "delete"} and api.history()["live_batch"]:
                    assert displayed == api.window().view_layer.as_pointer(), token
                    assert bindings == [(v.name, v.as_pointer()) for v in api.window().scene.view_layers], token
                assert read() == target, (token, read(), target)
                assert private_state(api) == private, token
                assert transcript() == chat, token
                rows.append(state(api))
                assert rows[-1]["packed"] == packed, token
                row = api.history()
                work.append(dict(token=token, kind=kind, **counts, **{k: row[k] for k in
                                 ("translation_in_place", "live_batch", "last_reread",
                                  "last_reused", "read_types", "declined")}))

    checkpoints = [values()]
    for socket in sockets(bpy.data):
        for v in (0.25, 0.75):
            socket.default_value = v
            push_edit("roughness")
            checkpoints.append(values())
    del socket
    replay("material", checkpoints)
    # The second undo crosses from a pushed transform to a material edit.
    burst = checkpoints[-5:]
    for i in range(30):
        bpy.data.objects[f"Extra{i:06}"].location.x += 1
    push_edit("burst locations")
    replay("burst", burst + [values()])
    checkpoints = [values()]
    for dx in (2, 5):
        for i in range(30):
            bpy.data.objects[f"Extra{i:06}"].location.x += dx
        push_edit("locations")
        checkpoints.append(values())
    replay("move", checkpoints)
    checkpoints = [values()]
    for amount in (3.0, 6.0):
        bpy.data.objects["Extra000022"]["settings"]["amount"] = amount
        bpy.data.objects["Extra000022"].update_tag()
        push_edit("nested property")
        checkpoints.append(values())
    replay("property", checkpoints)
    for kind in ("owned", "fresh"):
        checkpoints = [values()]
        if kind == "owned":
            replace_private_data(api)
            if shape == "shared":
                views = api.window().scene.render.views
                views.remove(views["Custom"])
                views.new("Custom").file_suffix = "_custom"
        bpy.data.objects["Extra000021"].location.y += 1
        api.push(kind)
        replay(kind, checkpoints + [values()])

    # An active-only change has no moved object to seed the layer hint.
    checkpoints = [values()]
    for i in (18, 19):
        api.window().view_layer.objects.active = bpy.data.objects[f"Extra{i:06}"]
        api.push("active base")
        checkpoints.append(values())
    replay("active", checkpoints)
    checkpoints = [values()]
    for i in (30, 31) * (20 if shape == "shared" else 2):
        w = api.window()
        with bpy.context.temp_override(window=w, screen=w.screen):
            layer = w.view_layer
            for obj in layer.objects:
                if obj.select_get(view_layer=layer):
                    obj.select_set(False, view_layer=layer)
            obj = bpy.data.objects[f"Extra{i:06}"]
            obj.select_set(True, view_layer=layer)
            layer.objects.active = obj
            assert bpy.ops.transform.translate('EXEC_DEFAULT', True, value=(1, 0, 0)) == {'FINISHED'}
        api.window().view_layer.update()
        assert values()[1][i][0] == checkpoints[-1][1][i][0] + 1
        checkpoints.append(values())
    if shape == "shared":
        replay("selection", checkpoints[-21:], redo_count=10)
        w = api.window()
        for i in range(40, 104):
            obj = bpy.data.objects[f"Extra{i:06}"]
            assert obj.hide_get(view_layer=w.scene.view_layers["Other layer"])
            assert not obj.hide_get(view_layer=w.view_layer)
    else:
        replay("selection", checkpoints)
    if shape != "local":
        # An unsupported scalar must exercise the native batch, preserving every layer.
        checkpoints = [values()]
        bpy.data.objects["Extra000031"].show_name = not checkpoints[0][2]
        api.push("object display")
        replay("batch", checkpoints + [values()])
    if shape == "shared":
        # The active Scene can swap in place when every ordered layer binding survives.
        checkpoints = [values()]
        api.window().scene.render.film_transparent = not checkpoints[0][-1]
        api.push("film transparency")
        replay("reader", checkpoints + [values()])
        for redraw in (False, True):
            kind = "timer_draw" if redraw else "timer_plain"
            checkpoints = [values()]
            w = api.window()
            current = w.view_layer
            other = next(layer for layer in w.scene.view_layers if layer != current)
            selected = bpy.data.objects["Extra000031"]
            assert selected.select_get(view_layer=current) and not selected.select_get(view_layer=other)
            del selected
            for index in range(4):
                if index in (0, 3):
                    for i in range(30):
                        bpy.data.objects[f"Extra{i:06}"].location.x += 0.001
                elif index == 2:
                    socket = next(sockets(bpy.data))
                    socket.default_value = socket.default_value
                    del socket
                # The writer layer can differ from the layer displayed during replay.
                if index == 0:
                    w.view_layer = other
                push_edit(f"{kind} {index}", redraw)
                if index == 0:
                    w.view_layer = current
                checkpoints.append(values())
            assert checkpoints[1] == checkpoints[2] == checkpoints[3], kind
            w.view_layer.update()
            del w, current, other
            replay(kind, checkpoints)
            for direction, start in (("undo", -8), ("redo", -4)):
                assert rows[start] == rows[start + 1] == rows[start + 2], (kind, direction)
    if shape in {"local", "shared"}:
        cases = runpy.run_path(str(Path(__file__).with_name("undo_press_membership.py")))
        cases["link_data" if shape == "local" else "shared_burst"](api, replay)
    return rows, work


def check_work(work):
    for row in work:
        if row["kind"] in {"duplicate", "parent", "delete", "link_data"}:
            assert not row["translation_in_place"] and row["last_reread"] > 0, row
            if row["kind"] != "link_data":
                # Both readers must preserve the displayed layer and all observer bases.
                assert row["read_types"].get("SC") == 1, row
            continue
        assert row.get("last_reused", 0) > 0, row
        if row["kind"] == "reader":
            assert 0 <= row["fallbacks"] <= row["relations"] <= 1, row
            assert row["live_batch"] and not row["translation_in_place"], row
            assert row["read_types"] == {"SC": 1} and row["last_reread"] == 1, row
        elif row["kind"] == "batch":
            assert 0 <= row["fallbacks"] <= row["relations"] <= 1, row
            assert row["live_batch"] and not row["translation_in_place"], row
            assert row["read_types"] == {"OB": 1} and row["last_reread"] == 1, row
        else:
            assert row["fallbacks"] == row["relations"] == 0, row
            assert row["translation_in_place"] and not row["live_batch"], row
            assert not row["read_types"] and row["last_reread"] == 0, row
