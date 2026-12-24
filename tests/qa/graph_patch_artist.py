# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Mixed hierarchy regression fixture for graph_patch_e2e.py, in a disposable factory file."""

import random
import sys
import time


def replay(bpy, opt, owner_edits):
    data, ctx, ops = bpy.data, bpy.context, bpy.ops
    scene, layer = ctx.scene, ctx.view_layer
    data.batch_remove(ids=list(scene.objects))
    for collection in list(scene.collection.children):
        data.collections.remove(collection)
    scene.sequence_editor_create()
    assert not scene.sequence_editor.strips
    lines = layer.freestyle_settings.linesets
    if not lines:
        lines.new("LineSet")
    assert len(lines) == 1
    if not scene.world:
        scene.world = data.worlds.new("World")

    class PaintSlot(bpy.types.PropertyGroup):
        material: bpy.props.PointerProperty(type=bpy.types.Material)

    class Part(bpy.types.PropertyGroup):
        collection: bpy.props.PointerProperty(type=bpy.types.Collection)
        paint_slots: bpy.props.CollectionProperty(type=PaintSlot)

    class Animation(bpy.types.PropertyGroup):
        action: bpy.props.PointerProperty(type=bpy.types.Action)

    class Platform(bpy.types.PropertyGroup):
        parts: bpy.props.CollectionProperty(type=Part)
        animations: bpy.props.CollectionProperty(type=Animation)

    for cls in (PaintSlot, Part, Animation, Platform):
        bpy.utils.register_class(cls)
    bpy.types.Scene.dt_platform = bpy.props.PointerProperty(type=Platform)
    platform = scene.dt_platform
    rng = random.Random(opt.seed)
    collections = [data.collections.new("Assembly") for _ in range(251)]
    rng.shuffle(collections)
    images = []
    materials = []
    for i in range(823):
        mat = data.materials.new("Finish")
        if i < 661:
            image = data.images.new("Texture", width=4, height=4)
            images.append(image)
            node = mat.node_tree.nodes.new("ShaderNodeTexEnvironment" if i < 2 else "ShaderNodeTexImage")
            node.image = image
            # Both settings should have the same dependencies for static images.
            node.image_user.use_auto_refresh = bool(i % 2)
            shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
            mat.node_tree.links.new(node.outputs[0], shader.inputs["Base Color"])
        materials.append(mat)

    def create(label, payload, parent, group):
        ob = data.objects.new(label, payload)
        ob.parent = parent
        ob["part"] = label
        ob["group"] = group
        collections[group].objects.link(ob)
        return ob

    root = create("Assembly", None, None, 0)
    animated = []
    for i in range(30):
        ob = create("Animated", None, animated[0] if i % 4 else root, 0)
        ob.keyframe_insert(data_path="location", frame=1)
        ob.keyframe_insert(data_path="rotation_euler", frame=2)
        animated.append(ob)
    fixed = [create("Pivot", None, root, 0) for _ in range(29)]
    for i in range(7):
        create("Lamp", data.lights.new("Lamp", "POINT"), None, 0)
    parents = [animated[0]] * 2161 + [animated[1]]
    parents.extend(animated[2 + i % 28] for i in range(2838))
    triangle = data.meshes.new("Triangle")
    triangle.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    for ob in animated:
        platform.animations.add().action = ob.animation_data.action
    for i, collection in enumerate(collections):
        part = platform.parts.add()
        part.collection = collection
        if i < 10:
            part.paint_slots.add().material = materials[i]

    parts = [None] * 29272
    order = list(range(len(parts)))
    rng.shuffle(order)
    meshes = []
    for i in range(27883):
        mesh = triangle.copy()
        if opt.empty_animdata:
            # Stress the previous per-mesh fallback without adding any FCurves.
            mesh.animation_data_create()
        mesh.materials.append(materials[i % len(materials)])
        meshes.append(mesh)
    rng.shuffle(meshes)
    for i in order:
        mesh = meshes[i % len(meshes)]
        parent = parents[i] if i < len(parents) else (root if i % 2 else fixed[i % 29])
        parts[i] = create("Panel", mesh, parent, i % 251)
    for i in range(6, 12):
        parts[i]["peer"] = parts[i + 251]
    # Force an early property expansion before this collection's first base.
    root["assembly"] = collections[1]
    parts[0]["finish"] = materials[1]
    parts[8].data["image"] = images[0]
    materials[1]["reference"] = materials[5]
    scene.world["linked"] = collections[3]
    collections[4]["linked"] = collections[7]
    parts[3].modifiers.new("Smooth", "SUBSURF")
    parts[3].modifiers.new("Wrap", "SHRINKWRAP").target = parts[2]
    for collection in collections:
        scene.collection.children.link(collection)
    # The eye hides drawing but preserves enabled bases and the graph workload.
    for collection in collections[28:]:
        layer.layer_collection.children[collection.name].hide_viewport = True
    # Both collections remain property roots. Only one still has original bases.
    collections[249].hide_viewport = True
    layer.layer_collection.children[collections[250].name].exclude = True
    assert len(scene.objects) == 29339
    print("PATCH_FIXTURE objects=29339 meshes=29272 animated=30 collections=251 hidden=223",
          file=sys.stderr, flush=True)

    cold = bytearray(128 << 20)

    def measure(label, edit):
        cold[::64] = bytes([rng.randrange(256)]) * (len(cold) // 64)
        print("PATCH_CASE", label, file=sys.stderr, flush=True)
        start = time.perf_counter()
        result = edit()
        layer.update()
        print("PATCH_TIME", label, (time.perf_counter() - start) * 1000,
              file=sys.stderr, flush=True)
        dg = ctx.evaluated_depsgraph_get()
        expected = [o for o in layer.objects if o.get("group") not in {249, 250}]
        assert [o.original for o in dg.view_layer_eval.objects] == expected
        assert parts[0].evaluated_get(dg).parent.original == animated[0]
        return result

    # Establish the full-sized graph even when the factory graph was tiny.
    measure("artist_open", lambda: None)
    warmup = measure("artist_baseline", lambda: create("Warmup", parts[0].data, root, 0))
    measure("artist_warmup", lambda: data.objects.remove(warmup, do_unlink=True))
    for ob, label in ((parts[0], "animated_parent"), (parts[5021], "root_parent")):
        for linked in (True, False):
            def duplicate():
                ops.object.select_all(action="DESELECT")
                ob.select_set(True)
                layer.objects.active = ob
                assert ops.object.duplicate(linked=linked) == {"FINISHED"}
                return layer.objects.active

            copy = measure(label + ("_linked" if linked else "_duplicate"), duplicate)
            assert copy != ob and copy.parent == ob.parent and (copy.data == ob.data) == linked
            name = copy.name
            deletion = label + ("_delete_linked" if linked else "_delete")
            assert measure(deletion, lambda: ops.object.delete(use_global=True)) == {"FINISHED"}
            assert name not in data.objects

    for group, label in ((249, "hidden"), (250, "excluded")):
        extra = measure(label + "_add", lambda: create("Indirect", parts[0].data, root, group))
        assert extra.name not in ctx.evaluated_depsgraph_get().view_layer_eval.objects
        measure(label + "_delete", lambda: data.objects.remove(extra, do_unlink=True))

    def retarget():
        parts[3].modifiers["Wrap"].target = parts[4]
        return create("Extra", parts[0].data, animated[0], 0)

    extra = measure("opaque_edit", retarget)
    measure("artist_recovery", lambda: data.objects.remove(extra, do_unlink=True))

    def blocker(enable):
        if enable:
            collections[1]["target"] = parts[0]
        else:
            del collections[1]["target"]
        return create("Cache test", parts[0].data, root, 0)

    test = measure("install_blocker", lambda: blocker(True))
    measure("property_neighbor", lambda: data.objects.remove(test, do_unlink=True))
    test = measure("clear_blocker", lambda: blocker(False))
    measure("cache_recovery", lambda: data.objects.remove(test, do_unlink=True))

    def change_slot():
        platform.parts[0].paint_slots[0].material = materials[11]
        return create("Changed property", parts[0].data, root, 0)

    extra = measure("property_edit", change_slot)
    measure("property_recovery", lambda: data.objects.remove(extra, do_unlink=True))
    owner_edits(bpy, opt, parts[25 * 251 + 12], collections[19], cold)
    print("PATCH_DONE", opt.seed, flush=True)
    if opt.gui:
        ops.wm.quit_blender()
