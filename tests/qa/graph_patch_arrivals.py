# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the distinction between IDs in Main and IDs already in this graph."""

# All object data kinds constructible with BlendData on the pinned version.
DATA = {"cameras": (), "lights": ("POINT",), "lightprobes": ("SPHERE",),
        "armatures": (), "lattices": (), "curves": ("CURVE",), "font": ("FONT",),
        "surface": ("SURFACE",), "metaballs": (), "hair_curves": (),
        "pointclouds": (), "volumes": (), "speakers": (), "grease_pencils": ()}
MESH = ("mesh", "material", "group", "image", "action", "driver", "key", "opaque")
CASES = tuple(DATA) + MESH + ("empty",)
REUSE = ("material", "group", "image")


def records():
    return ({f"arrival_{path}_{kind}" for path in ("first", "shared") for kind in CASES} |
            {"arrival_reuse_" + kind for kind in REUSE})


def exercise(bpy, action, collection, other):
    data, ctx = bpy.data, bpy.context

    def present():
        return {item.original.as_pointer() for item in ctx.evaluated_depsgraph_get().ids}

    # Keep the factory mesh and its real slots intact when startup provides it.
    cube = data.meshes.get("Cube")
    if cube is not None:
        assert cube.as_pointer() not in present()
        users = [data.objects.new("Factory User", cube) for _ in range(2)]
        for path, user in zip(("first", "shared"), users):
            action("arrival_factory_" + path, lambda: collection.objects.link(user))
            assert {cube.as_pointer(), user.as_pointer()} <= present()
        for user in reversed(users):
            action("arrival_factory_drop", lambda: data.objects.remove(user, do_unlink=True))
        assert cube.as_pointer() not in present()

    for kind in CASES:
        label = "Arrival " + kind
        if kind in DATA:
            table = "curves" if kind in {"font", "surface"} else kind
            payload = getattr(data, table).new(label, *DATA[kind])
        elif kind in MESH:
            payload = data.meshes.new(label)
            payload.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        else:
            payload = None
        first = data.objects.new(label, payload)
        other.collection.objects.link(first)
        roots = [payload] if payload else []
        if kind in {"material", "group", "image", "opaque"}:
            mat = data.materials.new(label)
            payload.materials.append(mat)
            roots.append(mat)
            if kind == "opaque":
                # This first user forces the mesh through the residual builder.
                first.constraints.new("LIMIT_DISTANCE")
                payload.materials.append(data.materials.new(label + " second"))
                payload.materials.append(mat)
            if kind in {"group", "image"}:
                group = data.node_groups.new(label, "ShaderNodeTree")
                mat.node_tree.nodes.new("ShaderNodeGroup").node_tree = group
                roots.append(group)
                if kind == "image":
                    tex = group.nodes.new("ShaderNodeTexImage")
                    tex.image = data.images.new(label, width=4, height=4)
                    tex.image_user.use_auto_refresh = False
                    roots.append(tex.image)
        if kind == "action":
            first.keyframe_insert(data_path="location", index=0, frame=1)
            roots.append(first.animation_data.action)
        if kind == "driver":
            source = data.objects.new("Arrival Driver Source", None)
            source.location.x = 2
            other.collection.objects.link(source)
            driver = first.driver_add("location", 0).driver
            var = driver.variables.new()
            var.type = "SINGLE_PROP"
            var.targets[0].id = source
            var.targets[0].data_path = "location[0]"
            driver.expression = var.name
        if kind == "key":
            first.shape_key_add(name="Basis")
            key = first.shape_key_add(name="Raised")
            key.data[0].co.z = 1
            key.value = 1
            roots.append(payload.shape_keys)
        # The second object shares the data and action, or copies the driver
        # and refers to the same target. An FCurve itself has no graph ID.
        second = first.copy() if kind in {"action", "driver"} else data.objects.new(label, payload)
        other.collection.objects.link(second)
        ctx.view_layer.update()
        expected = {item.as_pointer() for item in roots}
        assert not (present() & expected), kind
        for path, obj in (("first", first), ("shared", second)):
            assert obj.as_pointer() not in present()
            action(f"arrival_{path}_{kind}", lambda: collection.objects.link(obj))
            assert (expected | {obj.as_pointer()}) <= present(), (path, kind)
            evaluated = obj.evaluated_get(ctx.evaluated_depsgraph_get())
            if kind == "driver":
                assert evaluated.location.x == 2
            if kind == "key":
                assert abs(evaluated.data.vertices[0].co.z - 1) < 1e-6
            if kind == "action":
                assert obj.animation_data.action == roots[-1]
        if kind in REUSE:
            # The new mesh meets the retained graph one level deeper each time.
            geom = payload.copy()
            if kind != "material":
                fresh = data.materials.new(label + " alternate")
                geom.materials[0] = fresh
                tree = group if kind == "group" else group.copy()
                fresh.node_tree.nodes.new("ShaderNodeGroup").node_tree = tree
            third = data.objects.new(label, geom)
            other.collection.objects.link(third)
            ctx.view_layer.update()
            assert geom.as_pointer() not in present() and expected <= present()
            action("arrival_reuse_" + kind, lambda: collection.objects.link(third))
            assert (expected | {geom.as_pointer(), third.as_pointer()}) <= present()
            action("arrival_release_" + kind, lambda: collection.objects.unlink(third))
            data.objects.remove(third, do_unlink=True)
            ctx.view_layer.update()
        action("arrival_drop_" + kind, lambda: collection.objects.unlink(second))
        assert expected <= present()
        action("arrival_last_" + kind, lambda: collection.objects.unlink(first))
        assert not (expected & present()), kind
        data.objects.remove(second, do_unlink=True)
        data.objects.remove(first, do_unlink=True)
        if kind == "driver":
            data.objects.remove(source, do_unlink=True)
        ctx.view_layer.update()

    # Exercise the sticky VIEW_LAYER_EVAL bit as the final direct base
    # disappears and returns. Exchange the mesh/object pair in one batch too.
    window, original = ctx.window, ctx.scene
    window.scene = other
    ctx.view_layer.update()
    assert not other.objects
    a, b = (data.objects.new("Single", data.meshes.new("Single")) for _ in range(2))
    action("arrival_first_base", lambda: other.collection.objects.link(a))

    def swap():
        other.collection.objects.unlink(a)
        other.collection.objects.link(b)

    action("arrival_swap", swap)
    groups = [data.collections.new("Single Group") for _ in range(2)]

    def lose_last():
        other.collection.objects.unlink(b)
        for group in groups:
            other.collection.children.link(group)

    def regain_first():
        for group in groups:
            other.collection.children.unlink(group)
        other.collection.objects.link(a)

    action("arrival_last_base", lose_last)
    action("arrival_return_base", regain_first)
    action("arrival_clear", lambda: other.collection.objects.unlink(a))
    window.scene = original
    ctx.view_layer.update()


def validate(lines, mode):
    case = None
    updates = {}
    for line in lines:
        if line.startswith("PATCH_CASE "):
            case = line.split()[1]
        elif line.startswith("PATCH_TIME "):
            case = None
        elif case and line.startswith("MIXAR_DEG result="):
            fields = dict(pair.split("=", 1) for pair in line.split()[1:])
            assert fields["reason"] != "mismatch", line
            updates.setdefault(case, []).append(fields)
    required = records() | {"arrival_first_base", "arrival_swap", "arrival_last_base",
                            "arrival_return_base"}
    assert not required - updates.keys(), required - updates.keys()
    if mode == "verify":
        for kind in ("opaque", "lights"):
            for path, field in (("first", "unit_added"), ("last", "unit_removed")):
                key = f"arrival_{path}_{kind}"
                assert any(row["result"] == "patch" and int(row.get(field, 0)) >= 2
                           for row in updates.get(key, [])), (key, updates.get(key))
        shared = updates["arrival_shared_lights"]
        assert any(row["result"] == "patch" and int(row["added"]) == 1 and
                   int(row.get("unit_added", 0)) == 1 for row in shared), shared
        for kind, minimum in (("mesh", 2), ("material", 3), ("group", 4), ("image", 5), ("action", 3)):
            for path, count in (("first", minimum), ("shared", 1)):
                key = f"arrival_{path}_{kind}"
                assert any(row["result"] == "patch" and int(row["added"]) >= count
                           for row in updates[key]), (key, updates[key])
        assert any(row["result"] == "patch" and int(row["added"]) == 1
                   for row in updates["arrival_shared_opaque"]), updates["arrival_shared_opaque"]
        for kind in REUSE:
            key = "arrival_reuse_" + kind
            assert any(row["result"] == "patch" and int(row["added"]) >= 2
                       for row in updates[key]), (key, updates[key])
        for key in ("arrival_last_base", "arrival_return_base"):
            assert all(row["result"] == "full" for row in updates[key]), updates[key]
