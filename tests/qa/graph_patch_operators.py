# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Operator census and reader checks for graph_patch_e2e.py --operators."""

from collections import Counter, defaultdict
import os
import random
import sys
import time

LOCAL = ("instance_layer", "instance_external", "retarget", "nested_add", "nested_remove", "member_edit",
         "member_add", "member_remove", "member_hide", "move_collection", "link_collection",
         "paste", "link_data", "single_user", "convert", "join", "separate", "apply",
         "armature", "constraint", "driver", "animation_add", "animation_remove", "key", "nodes")
CASES = LOCAL + ("particle", "rigid", "scene_copy")


def schedule(seed, steps):
    rng = random.Random(seed)
    order = list(CASES)
    rng.shuffle(order)
    return order + rng.choices(CASES, k=steps)


def validate(lines, opt):
    counts, seen, failures = defaultdict(Counter), Counter(), []
    case = None
    for line in lines:
        if "reason=mismatch" in line or "result=mismatch" in line or "result=invalid" in line:
            failures.append(line)
        if line.startswith("PATCH_CASE "):
            assert case is None
            case = line.split()[1]
            seen[case] += 1
            updates = []
        elif line.startswith("MIXAR_DEG result=") and case:
            row = dict(f.split("=", 1) for f in line.split()[1:])
            counts[case][row["result"], row["reason"]] += 1
            updates.append(row)
        elif line.startswith("PATCH_TIME "):
            assert case == line.split()[1]
            history = case.startswith(("undo_", "redo_", "return_"))
            name = case.split("_", 1)[1] if history else case
            required = name in LOCAL or case.startswith("neighbor_")
            if not updates and (not history or required):
                failures.append((case, "missing update"))
            if opt.mode == "verify" and required:
                if any(r["result"] != "patch" or r.get("limit") != "verify" or
                       r.get("seeded") != "1" for r in updates):
                    failures.append((case, updates))
                if not history and not any(r.get("noop") == "0" for r in updates):
                    failures.append((case, "empty cut"))
            case = None

    print("operator | result | reason | updates | expected local")
    for name in sorted(counts):
        for (result, reason), n in counts[name].items():
            edit = name.split("_", 1)[1] if name.startswith(("undo_", "redo_", "return_")) else name
            print(name, result, reason, n, edit in LOCAL or name.startswith("neighbor_"), sep=" | ")
    for name, n in Counter(schedule(opt.seed, opt.steps)).items():
        assert seen[name] == seen["neighbor_" + name] == n, (name, seen)
        if name != "scene_copy":
            for prefix in ("undo_", "redo_", "return_"):
                assert seen[prefix + name] == n, name
    assert not case and not failures, failures[:6]


def replay(bpy, opt):
    assert os.environ.get("MIXAR_PER_TAB_UNDO") == "1"
    ctx, ops = bpy.context, bpy.ops

    def obj(name):
        return bpy.data.objects[name]

    def group(name):
        return bpy.data.collections[name]

    def update():
        ctx.view_layer.update()

    def run(op, **kw):
        assert op.poll(), op
        assert op("EXEC_DEFAULT", False, **kw) == {"FINISHED"}, op

    def select(*names):
        run(ops.object.select_all, action="DESELECT")
        for name in names:
            obj(name).select_set(True)
        ctx.view_layer.objects.active = obj(names[0])

    def create(name, data, collection=None):
        ob = bpy.data.objects.new(name, data)
        target = group(collection) if collection else ctx.scene.collection
        target.objects.link(ob)
        return ob

    def mesh(name, collection=None):
        me = bpy.data.meshes.new(name)
        me.from_pydata([(x + i * 3, y, 0) for i in range(2)
                        for x, y in ((0, 0), (1, 0), (0, 1))], [], [(0, 1, 2), (3, 4, 5)])
        return create(name, me, collection)

    def instance(name, target, collection=None):
        ob = create(name, None, collection)
        ob.instance_type = "COLLECTION"
        ob.instance_collection = group(target)

    def setup():
        for name in ("Source", "External", "Outer", "Inner", "Folder"):
            collection = bpy.data.collections.new(name)
            collection.use_fake_user = True
            if name in ("Source", "Folder"):
                ctx.scene.collection.children.link(collection)
        mesh("LayerMember", "Source")
        mesh("ExternalMember", "External")
        mesh("InnerMember", "Inner")
        mesh("OtherMember", "Inner")
        mesh("OuterMember", "Outer")
        instance("InnerInstance", "Inner", "Outer")
        instance("OuterInstance", "Outer")
        instance("SecondInstance", "Inner")
        ctx.scene["linked_assembly"] = group("Outer")
        # An object already in the layer can join the deep path independently.
        mesh("Mobile", "Folder")
        instance("FolderNested", "Inner", "Folder")
        instance("LayerInstance", "Folder")
        mesh("Victim")
        mesh("Donor").data["source"] = "Donor"
        create("Shared", obj("Donor").data)
        mesh("JoinOther")
        mesh("Applied").modifiers.new("Smooth", "SUBSURF")
        mesh("Animated").keyframe_insert(data_path="location", index=0, frame=1)
        curve = bpy.data.curves.new("ConvertMe", "CURVE")
        path = curve.splines.new("POLY")
        path.points.add(1)
        path.points[0].co, path.points[1].co = (0, 0, 0, 1), (1, 0, 0, 1)
        create("ConvertMe", curve)
        run(ops.object.armature_add, enter_editmode=False)
        ctx.view_layer.objects.active.name = "Bones"
        ctx.view_layer.active_layer_collection = ctx.view_layer.layer_collection
        root = create("PasteRoot", None)
        root.keyframe_insert(data_path="location", index=0, frame=1)
        material = bpy.data.materials.new("PasteMaterial")
        for i in range(49):
            part = mesh("Part%d" % i)
            part.parent = root
            part.data.materials.append(material)
        for i in range(opt.objects):
            create("Spare%d" % i, obj("Donor").data)
        update()
        select("PasteRoot", *("Part%d" % i for i in range(49)))
        run(ops.view3d.copybuffer)
        update()

    def prepare(name):
        names = {"link_data": ("Donor", "Victim"), "single_user": ("Shared",),
                 "convert": ("ConvertMe",), "apply": ("Applied",),
                 "animation_remove": ("Animated",), "join": ("Victim", "JoinOther")}
        select(*names.get(name, ("Victim",)))
        ctx.view_layer.active_layer_collection = ctx.view_layer.layer_collection

    def edit(name):
        victim = obj("Victim")
        if name in ("instance_layer", "instance_external"):
            target = "Source" if name == "instance_layer" else "External"
            run(ops.object.collection_instance_add, collection=target)
            assert ctx.active_object.instance_collection == group(target)
        elif name == "retarget":
            obj("SecondInstance").instance_collection = group("External")
        elif name == "nested_add":
            instance("ExtraNested", "Inner", "Outer")
        elif name == "nested_remove":
            bpy.data.objects.remove(obj("InnerInstance"), do_unlink=True)
        elif name == "member_edit":
            obj("InnerMember").modifiers.new("Member bevel", "BEVEL")
        elif name == "member_add":
            mesh("NewMember", "Inner")
        elif name == "member_remove":
            group("Inner").objects.unlink(obj("OtherMember"))
        elif name == "member_hide":
            obj("InnerMember").hide_viewport = True
        elif name in ("link_collection", "move_collection"):
            group("Inner").objects.link(obj("Mobile"))
            if name == "move_collection":
                group("Folder").objects.unlink(obj("Mobile"))
        elif name == "paste":
            count = len(ctx.scene.objects)
            run(ops.view3d.pastebuffer)
            assert len(ctx.scene.objects) == count + 50
        elif name == "link_data":
            run(ops.object.make_links_data, type="OBDATA")
            assert victim.data == obj("Donor").data
        elif name == "single_user":
            run(ops.object.make_single_user, obdata=True)
            assert obj("Shared").data != obj("Donor").data
        elif name == "convert":
            run(ops.object.convert, target="MESH")
        elif name == "join":
            run(ops.object.join)
        elif name == "separate":
            run(ops.mesh.separate, type="LOOSE")
        elif name == "apply":
            run(ops.object.modifier_apply, modifier="Smooth")
        elif name == "armature":
            victim.modifiers.new("Skin", "ARMATURE").object = obj("Bones")
        elif name == "constraint":
            victim.constraints.new("COPY_LOCATION").target = obj("Donor")
        elif name == "driver":
            curve = victim.driver_add("location", 2)
            curve.driver.type = "AVERAGE"
            var = curve.driver.variables.new()
            var.type = "SINGLE_PROP"
            var.targets[0].id = obj("Donor")
            var.targets[0].data_path = "location[0]"
        elif name == "animation_add":
            victim.keyframe_insert(data_path="location", index=1, frame=1)
        elif name == "animation_remove":
            obj("Animated").animation_data_clear()
        elif name == "key":
            run(ops.object.shape_key_add, from_mix=False)
        elif name == "particle":
            run(ops.object.particle_system_add)
        elif name == "rigid":
            run(ops.rigidbody.object_add, type="ACTIVE")
        elif name == "nodes":
            run(ops.node.new_geometry_nodes_modifier)
            tree = victim.modifiers[-1].node_group
            assert sorted(n.bl_idname for n in tree.nodes) == ["NodeGroupInput", "NodeGroupOutput"]
            assert len(tree.links) == 1
        elif name == "scene_copy":
            run(ops.scene.new, type="LINK_COPY")
        else:
            raise AssertionError(name)

    def state():
        dg = ctx.evaluated_depsgraph_get()
        assert dg.scene_eval.original == ctx.scene
        assert [o.original for o in dg.view_layer_eval.objects] == list(ctx.view_layer.objects)
        ids = {item.original.as_pointer() for item in dg.ids}
        result = []
        for ob in bpy.data.objects:
            if ob.as_pointer() not in ids:
                continue
            ev = ob.evaluated_get(dg)
            assert ev.original == ob
            if ob.data:
                assert ob.data.as_pointer() in ids
                if not ob.modifiers and ob.type == "MESH" and not ob.data.shape_keys:
                    assert ob.data.evaluated_get(dg).original == ob.data, ob.name
                    assert ev.data.get("source") == ob.data.get("source"), ob.name
            if ob.instance_collection:
                assert ev.instance_collection.original == ob.instance_collection
            adt = ob.animation_data
            result.append((ob.name, ob.type, ob.data.name if ob.data else "",
                           ob.instance_collection.name if ob.instance_collection else "",
                           tuple(sorted(c.name for c in ob.users_collection)),
                           tuple(m.type for m in ob.modifiers), len(ob.constraints), ob.hide_viewport,
                           bool(adt and adt.action), bool(adt and adt.drivers), bool(ob.rigid_body),
                           bool(getattr(ob.data, "shape_keys", None))))
        return ctx.scene.name, sorted(result)

    def measure(label, fn):
        print("PATCH_CASE", label, file=sys.stderr, flush=True)
        start = time.perf_counter()
        fn()
        update()
        print("PATCH_TIME", label, 1000 * (time.perf_counter() - start), file=sys.stderr, flush=True)
        return state()

    def push(label):
        assert ops.ed.undo_push(message=label) == {"FINISHED"}

    def neighbor():
        mesh("Unrelated")

    setup()
    # Seed after constructing the mixed fixture even if an operator built a temporary graph.
    obj("Victim").hide_viewport = True
    obj("Victim").hide_viewport = False
    update()
    for step, case in enumerate(schedule(opt.seed, opt.steps)):
        print("PATCH_STEP", opt.seed, step, case, file=sys.stderr, flush=True)
        prepare(case)
        update()
        before = state()
        push("Before " + case)
        after = measure(case, lambda: edit(case))
        assert before != after, case
        if case == "scene_copy":
            measure("neighbor_" + case, neighbor)
            ctx.window.scene = bpy.data.scenes[before[0]]
            bpy.data.objects.remove(obj("Unrelated"), do_unlink=True)
            bpy.data.scenes.remove(bpy.data.scenes[after[0]])
            update()
            continue
        push("After " + case)
        # Exercise the next dirty tag with the operator's result still present.
        measure("neighbor_" + case, neighbor)
        bpy.data.objects.remove(obj("Unrelated"), do_unlink=True)
        update()
        for prefix, op, expected in (("undo_", ops.ed.undo, before), ("redo_", ops.ed.redo, after),
                                     ("return_", ops.ed.undo, before)):
            assert measure(prefix + case, lambda: run(op)) == expected, (step, case, prefix)
    print("PATCH_DONE", opt.seed, flush=True)
    if opt.gui:
        ops.wm.quit_blender()
