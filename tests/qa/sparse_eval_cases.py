# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Object-mode and scene-copy probes shared by the three background runs."""


def exercise(bpy, action, obj, group, space, seed):
    ctx, data = bpy.context, bpy.data
    scene, layer = ctx.scene, ctx.view_layer
    ops = bpy.ops.object

    def run(name, **kwargs):
        def invoke():
            status = getattr(ops, name)(**kwargs)
            assert status == {'FINISHED'}, (name, kwargs, status)
        action(name + "_" + kwargs.get("action", kwargs.get("direction", "exec")), invoke)

    def only(ob):
        ops.select_all(action="DESELECT")
        ob.select_set(True)
        layer.objects.active = ob

    def setup():
        for name in ("Pair.L", "Pair.R"):
            scene.collection.objects.link(data.objects.new(name, obj(9).data))
        camera = data.objects.new("SelectionCamera", data.cameras.new("Camera"))
        scene.collection.objects.link(camera)
        scene.camera = camera
        scene.timeline_markers.new("Cut", frame=3).camera = camera
        effect = scene.compositor_effects.new("Probe")
        effect.node_group = data.node_groups.new("Probe", "CompositorNodeTree")
        scene.sequence_editor_create().strips.new_effect(
            name="Tint", type="COLOR", channel=1, frame_start=1, length=10)

    def untagged():
        scene["probe"] = {"number": 42, "values": [1, 3, 5]}
        obj(8).select_set(not obj(8).select_get())

    action("untagged", untagged)
    evaluated = ctx.evaluated_depsgraph_get().scene_eval
    assert evaluated["probe"]["number"] == 42
    assert list(evaluated["probe"]["values"]) == [1, 3, 5]

    def nested_edit():
        scene["probe"]["values"][1] = 17
        layer.objects.active = obj(9)

    action("nested_property", nested_edit)
    assert ctx.evaluated_depsgraph_get().scene_eval["probe"]["values"][1] == 17

    def click_source():
        obj(1).parent = obj(0)
        only(obj(1))

    def click_operator():
        # The native operator deselects, selects a new base and calls base_activate.
        assert ops.select_grouped(type="PARENT", extend=False) == {"FINISHED"}

    action("click_source", click_source)
    action("click_operator", click_operator)
    evaluated = ctx.evaluated_depsgraph_get().view_layer_eval
    assert evaluated.objects.active.name == obj(0).name
    assert [o.name for o in evaluated.objects.selected] == [obj(0).name]

    def active_collection():
        layer.objects.active = obj(2)
        layer.layer_collection.children[group.name].hide_viewport = True

    action("active_collection", active_collection)
    evaluated = ctx.evaluated_depsgraph_get().view_layer_eval
    assert evaluated.objects.active.name == obj(2).name
    assert evaluated.layer_collection.children[group.name].hide_viewport
    action("restore_collection", lambda: setattr(layer.layer_collection.children[group.name],
                                                 "hide_viewport", False))

    def active_property():
        layer["layer_probe"] = {"value": 91}
        layer.objects.active = obj(3)

    action("active_property", active_property)
    evaluated = ctx.evaluated_depsgraph_get().view_layer_eval
    assert evaluated.objects.active.name == obj(3).name
    assert evaluated["layer_probe"]["value"] == 91
    action("owned_data", setup)
    action("owned_selection", lambda: obj(8).select_set(not obj(8).select_get()))
    evaluated = ctx.evaluated_depsgraph_get().scene_eval
    assert evaluated.timeline_markers["Cut"].camera.name == scene.camera.name
    assert evaluated.compositor_effects[0].node_group.name == "Probe"
    assert (evaluated.sequence_editor.strips["Tint"].frame_final_end ==
            scene.sequence_editor.strips["Tint"].frame_final_end)

    for mode in ("SELECT", "INVERT", "TOGGLE", "DESELECT"):
        run("select_all", action=mode)
    run("select_random", ratio=0.4, seed=seed)
    run("select_by_type", type="MESH")
    run("select_camera")
    run("select_same_collection", collection=group.name)
    run("select_pattern", pattern="Pair.L", extend=False)
    run("select_mirror", extend=False)
    assert data.objects["Pair.R"].select_get()
    action("linked_source", lambda: only(obj(9)))
    run("select_linked", type="OBDATA")
    action("hierarchy_source", lambda: only(obj(0)))
    run("select_more")
    action("child_only", lambda: only(obj(1)))
    run("select_less")
    action("parent_only", lambda: only(obj(0)))
    run("select_grouped", type="CHILDREN")
    action("parent_active", lambda: only(obj(0)))
    run("select_hierarchy", direction="CHILD")
    run("select_hierarchy", direction="PARENT")

    target = obj(8)

    def setup_generated():
        only(target)
        target.data.uv_layers.new(name="UVMap")
        material = data.materials.new("Generated")
        tree = material.node_tree
        coords = tree.nodes.new("ShaderNodeTexCoord")
        bsdf = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
        tree.links.new(coords.outputs["Generated"], bsdf.inputs["Base Color"])
        target.data.materials.append(material)
        deform = target.modifiers.new("Deform", "DISPLACE")
        deform.direction = "Z"
        for frame, strength in [(1, 0.25), (4, 0.75)]:
            deform.strength = strength
            deform.keyframe_insert(data_path="strength", frame=frame)

    action("generated_setup", setup_generated)
    for shading, frame in (("SOLID", 1), ("MATERIAL", 4), ("SOLID", 2)):
        action("shading_" + shading, lambda: setattr(space.shading, "type", shading))
        action("shading_select", lambda: obj(3).select_set(not obj(3).select_get()))
        action("deform", lambda: scene.frame_set(frame))
    action("paint_source", lambda: only(target))
    for mode in ("VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT"):
        action(mode, lambda: ops.mode_set(mode=mode))
        assert target.mode == mode
        action("paint_select", lambda: obj(4).select_set(not obj(4).select_get()))
        action("paint_exit", lambda: ops.mode_set(mode="OBJECT"))
        assert target.mode == "OBJECT"
    action("reset_frame", lambda: scene.frame_set(1))
