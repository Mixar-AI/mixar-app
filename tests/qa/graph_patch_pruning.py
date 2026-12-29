# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise consumer transitions on data-blocks reachable only through ID properties."""

KINDS = ("action", "mesh", "shader")
EDITS = tuple("property_" + name for name in (*KINDS, "parent", "instance"))
STEPS = ("first", "last", "gap_add", "gap_drop", "regain", "release")


def install(bpy, parent):
    scene, data = bpy.context.scene, bpy.data
    bpy.types.Scene.graph_patch_action = bpy.props.PointerProperty(type=bpy.types.Action)
    # The donor never enters the graph. Leave only the RNA property holding its action.
    donor = data.objects.new("Property donor", None)
    for frame in (1, 9):
        donor.location.x = frame
        donor.keyframe_insert(data_path="location", index=0, frame=frame)
    scene.graph_patch_action = donor.animation_data.action
    data.objects.remove(donor, do_unlink=True)
    lod = data.meshes.new("Property LOD")
    lod.from_pydata([(7, 0, 0), (0, 1, 0), (0, 0, 1)], [], [(0, 1, 2)])
    scene["lod"] = lod
    group = data.node_groups.new("Property clock", "ShaderNodeTree")
    clock = group.nodes.new("ShaderNodeAttribute")
    clock.attribute_type = "VIEW_LAYER"
    clock.attribute_name = "frame_current"
    scene["clock"] = group
    scene["parent_input"] = parent
    collection = data.collections.new("Property collection")
    collection.objects.link(parent)
    scene["instanced_input"] = collection


def use(bpy, kind, user):
    scene, data = bpy.context.scene, bpy.data
    if kind == "action":
        adt = user.animation_data_create()
        adt.action = scene.graph_patch_action
        adt.action_slot = adt.action.slots[0]
    elif kind == "mesh":
        user.data = scene["lod"]
    elif kind == "shader":
        material = data.materials.new("Clock user")
        material.node_tree.nodes.new("ShaderNodeGroup").node_tree = scene["clock"]
        user.data.materials.append(material)
    elif kind == "parent":
        user.parent = scene["parent_input"]
    elif kind == "instance":
        user.instance_type = "COLLECTION"
        user.instance_collection = scene["instanced_input"]
    else:
        raise AssertionError(kind)


def check_frames(bpy, kind, user):
    scene = bpy.context.scene
    changed = set()

    def updates(current, graph):
        if current == scene and graph.view_layer.name == bpy.context.view_layer.name:
            changed.update(item.id.original.as_pointer() for item in graph.updates)

    handlers = bpy.app.handlers.frame_change_post
    handlers.append(updates)
    try:
        for frame in (9, 1):
            changed.clear()
            if kind == "mesh":
                scene["lod"].vertices[0].co.x = frame + 7
                scene["lod"].update()
            scene.frame_set(frame)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = user.evaluated_get(dg)
            if kind == "action":
                assert abs(ev.matrix_world.translation.x - frame) < 1e-5, (frame, ev.location.x)
            elif kind == "mesh":
                assert ev.data.vertices[0].co.x == frame + 7
                assert scene["lod"].evaluated_get(dg).original == scene["lod"]
            else:
                # Shader sockets have no CPU result in background. Check the frame
                # delivered to the evaluated graph and propagation to the material.
                assert dg.scene_eval.frame_current == frame
                assert scene["clock"].as_pointer() in changed, changed
                assert user.data.materials[0].as_pointer() in changed, changed
                assert ev.material_slots[0].material.original == user.data.materials[0]
    finally:
        handlers.remove(updates)


def exercise(bpy, action, collection, parent):
    scene, data = bpy.context.scene, bpy.data
    target = data.objects.new("Clock target", None)
    collection.objects.link(target)
    install(bpy, parent)
    bpy.context.view_layer.update()
    ids = {item.original.as_pointer() for item in bpy.context.evaluated_depsgraph_get().ids}
    for root in (scene.graph_patch_action, scene["lod"], scene["clock"]):
        assert root.as_pointer() in ids, root.name

    for kind in KINDS:
        def gain():
            ob = target
            if kind != "action":
                mesh = scene["lod"] if kind == "mesh" else data.meshes.new("Clock mesh")
                ob = data.objects.new("Property user", mesh)
                collection.objects.link(ob)
            if kind != "mesh":
                use(bpy, kind, ob)
            return ob

        def lose():
            if kind == "action":
                target.animation_data_clear()
            else:
                data.objects.remove(user, do_unlink=True)

        def step(label, fn):
            return action(f"prune_{kind}_{label}", fn)

        user = step("first", gain)
        check_frames(bpy, kind, user)
        step("last", lose)
        gap = data.objects.new("Unrelated gap", None)
        step("gap_add", lambda: collection.objects.link(gap))
        step("gap_drop", lambda: data.objects.remove(gap, do_unlink=True))
        user = step("regain", gain)
        check_frames(bpy, kind, user)
        step("release", lose)

    data.objects.remove(target, do_unlink=True)
    scene.property_unset("graph_patch_action")
    del bpy.types.Scene.graph_patch_action
    for key in ("lod", "clock", "parent_input", "instanced_input"):
        del scene[key]
    bpy.context.view_layer.update()


def validate(lines):
    required = {f"prune_{kind}_{step}" for kind in KINDS for step in STEPS}
    hits = set()
    case = None
    for line in lines:
        if line.startswith("PATCH_CASE "):
            case = line.split()[1]
        elif line.startswith("PATCH_TIME "):
            case = None
        elif case in required and line.startswith("MIXAR_DEG result="):
            row = dict(field.split("=", 1) for field in line.split()[1:])
            assert row["result"] == "patch" and row["limit"] == "verify", (case, line)
            if row["noop"] == "0":
                hits.add(case)
    assert required == hits, required - hits
