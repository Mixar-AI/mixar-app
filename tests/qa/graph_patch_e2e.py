# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Disposable scene replay. Run with Python and --binary PATH, or as a background --python script.

The outer runner aggregates the native stderr records and enforces coverage. Direct in-app
execution prints each native record plus operator timings. No user file is saved.
"""

import argparse
import os
from pathlib import Path
import random
import runpy
import sys
import time


SESSIONS = runpy.run_path(str(Path(__file__).with_name("undo_mode_cases.py")))
EDITS = runpy.run_path(str(Path(__file__).with_name("graph_patch_edits.py")))
OPERATORS = runpy.run_path(str(Path(__file__).with_name("graph_patch_operators.py")))
WALK = runpy.run_path(str(Path(__file__).with_name("graph_patch_walk.py")))
EDITOR = runpy.run_path(str(Path(__file__).with_name("graph_patch_editor.py")))
PRUNING = runpy.run_path(str(Path(__file__).with_name("graph_patch_pruning.py")))
ARRIVALS = runpy.run_path(str(Path(__file__).with_name("graph_patch_arrivals.py")))


def press_relations(lines):
    # A stable graph needs no call to the builder. Any requested update must patch.
    for line in lines:
        if "MIXAR_DEG result=" in line:
            assert "result=patch " in line and "reason=ok " in line, line


def options(args):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary")
    parser.add_argument("--bystanders", action="store_true")
    parser.add_argument("--operators", action="store_true", help="Random operator census and undo")
    parser.add_argument("--walk", action="store_true", help="Reader walks with linked stacks")
    parser.add_argument("--editor", action="store_true", help="Small factory and second scene editor stress")
    parser.add_argument("--objects", type=int)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--seed", type=int, default=73)
    parser.add_argument("--mode", choices=["verify", "trace", "full"], default="verify")
    parser.add_argument("--artist", action="store_true")
    parser.add_argument("--empty-animdata", action="store_true",
                        help="Also allocate empty animation containers on the artist fixture meshes")
    parser.add_argument("--baseline", action="store_true", help="Require the old budget refusal with no patch hits")
    parser.add_argument("--gui", action="store_true")
    opt = parser.parse_args(args)
    if opt.operators and (opt.walk or opt.editor or opt.artist or opt.baseline):
        parser.error("--operators uses a separate factory scene")
    if opt.walk and (opt.editor or opt.artist or opt.baseline or opt.mode == "full"):
        parser.error("--walk runs its own scene in verify or trace mode")
    if opt.editor and (opt.artist or opt.baseline):
        parser.error("--editor uses its own factory scenes")
    if opt.objects is None:
        opt.objects = 160 if opt.operators else 10 if opt.editor or opt.walk else 1000
    if opt.steps is None:
        opt.steps = 10 if opt.operators else 600 if opt.editor else 6 if opt.walk else 60
    if opt.objects < (0 if opt.editor else 4) or opt.steps < 0:
        parser.error("Invalid object or step count")
    if opt.empty_animdata and not opt.artist:
        parser.error("--empty-animdata needs --artist")
    return opt


def environment(mode):
    return dict(MIXAR_DEG_TRACE="1", MIXAR_DEG_VERIFY=str(int(mode == "verify")),
                MIXAR_DEG_EVAL_VERIFY=str(int(mode == "verify")),
                MIXAR_DEG_FORCE_FULL=str(int(mode == "full")))


summary = runpy.run_path(str(Path(__file__).with_name("graph_patch_summary.py")))["summary"]


def run(opt):
    command = [opt.binary, "--factory-startup"]
    if not opt.gui:
        command.append("--background")
    command += ["--python-exit-code", "1", "--python", str(Path(__file__).resolve()), "--",
                "--objects", str(opt.objects), "--steps", str(opt.steps), "--seed", str(opt.seed),
                "--mode", opt.mode]
    if opt.bystanders:
        command.append("--bystanders")
    if opt.operators:
        command.append("--operators")
    if opt.walk:
        command.append("--walk")
    if opt.editor:
        command.append("--editor")
    if opt.artist:
        command.append("--artist")
        if opt.empty_animdata:
            command.append("--empty-animdata")
    if opt.gui:
        command.append("--gui")
    records = []
    env = {**os.environ, **environment(opt.mode)}
    if opt.editor or opt.walk or opt.operators:
        env["MIXAR_PER_TAB_UNDO"] = "1"
    from qa_child import captured
    result = captured(command, env, "graph")
    print(result.stdout, flush=True)
    for line in result.stdout.splitlines(keepends=True):
        if line.startswith(("PATCH_", "MIXAR_DEG ", "MIXAR_VIS ", "MIXAR_DEG_EVAL ")):
            records.append(line)
    assert result.returncode == 0, result.returncode
    assert any(line.startswith("PATCH_DONE") for line in records)
    if opt.bystanders:
        SESSIONS["validate"](records, opt)
        if opt.mode == 'verify':
            SESSIONS["verify_coverage"](opt.binary)
        return
    if opt.operators:
        return OPERATORS["validate"](records, opt)
    if opt.walk:
        return WALK["validate"](records, opt)
    if opt.editor:
        return EDITOR["validate"](records, opt.steps, opt.mode)
    summary(records, opt.mode, opt.baseline, background=not opt.gui)
    if not opt.artist and not opt.baseline:
        ARRIVALS["validate"](records, opt.mode)
        if opt.mode == "verify":
            PRUNING["validate"](records)


def replay(bpy, opt):
    os.environ.update(environment(opt.mode))
    if opt.bystanders:
        return SESSIONS["graph_replay"](bpy, opt)
    if opt.operators:
        return OPERATORS["replay"](bpy, opt)
    if opt.walk:
        return WALK["replay"](bpy, opt)
    if opt.editor:
        return EDITOR["replay"](bpy, opt)
    if opt.artist:
        fixture = Path(__file__).with_name("graph_patch_artist.py")
        return runpy.run_path(str(fixture))["replay"](bpy, opt, EDITS["replay"])
    ctx, data, ops = bpy.context, bpy.data, bpy.ops
    rng = random.Random(opt.seed)
    window = ctx.window
    scene = data.scenes.new("Graph QA")
    window.scene = scene
    other = data.scenes.new("Graph Other")
    other_name = other.name
    primary = scene.name
    layer2 = scene.view_layers.new("Graph Second").name
    home = ctx.view_layer.name
    left, right = [data.collections.new("Graph " + name) for name in ("Left", "Right")]
    for collection in (left, right):
        scene.collection.children.link(collection)
    left_name, right_name = left.name, right.name
    material = data.materials.new("Graph Surface")
    tree = material.node_tree
    image = data.images.new("Graph Image", width=4, height=4)
    group = data.node_groups.new("Graph Group", "ShaderNodeTree")
    group.interface.new_socket(name="Factor", in_out="INPUT", socket_type="NodeSocketFloat")
    tex = group.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.image_user.use_auto_refresh = False
    tree.nodes.new("ShaderNodeGroup").node_tree = group
    tree.nodes.new("ShaderNodeAttribute").attribute_name = "color"
    scene.world = data.worlds.new("Graph World")
    mesh = data.meshes.new("Graph Triangle")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.materials.append(material)
    mesh.materials.append(material)
    mesh_name = mesh.name
    root = data.objects.new("Graph Parent", None)
    root.location.x = 3
    left.objects.link(root)
    root_name = root.name
    names = []
    for i in range(opt.objects - 1):
        obj = data.objects.new("Graph Mesh", mesh)
        obj.parent = root
        obj.location.x = i
        left.objects.link(obj)
        names.append(obj.name)
    anchor, target = names[0], names[-1]
    # Keep the complex neighbors present for every positive control.
    def neighbor(label):
        obj = data.objects.new(label, mesh.copy())
        right.objects.link(obj)
        return obj

    animated = neighbor("Graph Animated")
    animated.keyframe_insert(data_path="location", frame=1)
    detailed = neighbor("Graph Subdivision")
    detailed.modifiers.new("Surface", "SUBSURF")
    wrapped = neighbor("Graph Shrinkwrap")
    wrapped.modifiers.new("Wrap", "SHRINKWRAP").target = detailed
    lamp = data.objects.new("Graph Light", data.lights.new("Graph Lamp", "POINT"))
    right.objects.link(lamp)
    disabled = neighbor("Graph Disabled")
    disabled.hide_viewport = True
    skipped = {disabled.name}
    for label in ("Hidden", "Excluded"):
        collection = data.collections.new("Graph " + label)
        scene.collection.children.link(collection)
        obj = data.objects.new("Graph " + label, mesh)
        collection.objects.link(obj)
        if label == "Hidden":
            collection.hide_viewport = True
        else:
            for layer in scene.view_layers:
                layer.layer_collection.children[collection.name].exclude = True
        skipped.add(obj.name)
    ctx.view_layer.update()

    def check():
        layer = ctx.view_layer
        layer.update()
        dg = ctx.evaluated_depsgraph_get()
        assert dg.scene_eval.original == ctx.scene
        assert dg.view_layer_eval.name == layer.name
        actual = [o.original.as_pointer() for o in dg.view_layer_eval.objects]
        expected = [o.as_pointer() for o in layer.objects if o.name not in skipped]
        assert actual == expected, "evaluated base order"
        if ctx.scene.name == primary:
            a = data.objects[anchor].evaluated_get(dg)
            assert a.parent.original.name == root_name
            assert data.meshes[mesh_name].evaluated_get(dg).original.name == mesh_name
            assert abs(a.matrix_world.translation.x - 3.0) < 1e-5
            assert a.material_slots[0].material.original == a.material_slots[1].material.original

    def action(case, fn):
        print("PATCH_CASE", case, file=sys.stderr, flush=True)
        start = time.perf_counter()
        result = fn()
        ctx.view_layer.update()
        elapsed = (time.perf_counter() - start) * 1000
        print("PATCH_TIME", case, f"{elapsed:.3f}", file=sys.stderr, flush=True)
        check()
        return result

    def select(obj):
        ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        ctx.view_layer.objects.active = obj

    def duplicate(linked):
        original = data.objects[anchor]
        select(original)
        assert ops.object.duplicate(linked=linked) == {"FINISHED"}
        new = ctx.view_layer.objects.active
        assert new != original and (new.data == original.data) == linked
        assert new.parent == original.parent
        return new.name

    def remove(name):
        select(data.objects[name])
        assert ops.object.delete(use_global=True) == {"FINISHED"}
        assert name not in data.objects

    def add(parent=None, unique=False):
        geom = data.meshes[mesh_name]
        if unique:
            geom = geom.copy()
            geom.materials.append(data.materials.new("Graph New"))
        obj = data.objects.new("Graph Added", geom)
        obj.parent = data.objects[parent or root_name]
        data.collections[left_name].objects.link(obj)
        return obj.name

    check()
    for linked in (True, False):
        name = action("linked" if linked else "duplicate", lambda: duplicate(linked))
        action("delete_linked" if linked else "delete", lambda: remove(name))
    name = action("add", lambda: add(unique=True))
    action("middle_delete", lambda: remove(names[len(names) // 2]))
    action("delete", lambda: remove(name))

    def multi():
        name = add()
        right.objects.link(data.objects[name])
        return name

    name = action("multi_add", multi)
    action("multi_delete", lambda: remove(name))

    def shared_shader():
        name = add(unique=True)
        new = data.objects[name].data.materials[-1].node_tree
        new.nodes.new("ShaderNodeGroup").node_tree = group
        attr = new.nodes.new("ShaderNodeAttribute")
        attr.attribute_type = "VIEW_LAYER"
        attr.attribute_name = "frame_current"
        return name

    shader_name = action("shared_shader", shared_shader)
    action("delete", lambda: remove(shader_name))

    def retarget():
        wrapped.modifiers["Wrap"].target = animated
        return add()

    name = action("opaque_edit", retarget)
    action("opaque_neighbor", lambda: remove(name))
    if opt.objects >= 3000:
        batch = action("batch_add", lambda: [add() for _ in range(500)])

        def batch_delete():
            ops.object.select_all(action="DESELECT")
            for key in batch:
                data.objects[key].select_set(True)
            ctx.view_layer.objects.active = data.objects[batch[0]]
            assert ops.object.delete(use_global=True) == {"FINISHED"}
            assert not any(key in data.objects for key in batch)

        action("batch_delete", batch_delete)

    def family():
        parent = add(unique=True)
        return parent, add(parent), add(parent)

    family_names = action("subtree_add", family)

    def remove_family():
        ops.object.select_all(action="DESELECT")
        for key in family_names:
            data.objects[key].select_set(True)
        ctx.view_layer.objects.active = data.objects[family_names[0]]
        assert ops.object.delete(use_global=True) == {"FINISHED"}
        assert not any(key in data.objects for key in family_names)

    action("subtree_delete", remove_family)
    if not opt.baseline:
        ARRIVALS["exercise"](bpy, action, left, other)
        if opt.mode == "verify":
            PRUNING["exercise"](bpy, action, left, root)

    def change(case):
        if case in ("linked", "duplicate", "add"):
            pool.append(action(case, add if case == "add" else lambda: duplicate(case == "linked")))
            return
        if case == "delete":
            name = pool.pop(rng.randrange(len(pool))) if pool else action("add", add)
            action(case, lambda: remove(name))
            return
        if case == "undo":
            def push(label):
                return ops.ed.undo_push(message=label) == {"FINISHED"}

            if not ops.ed.undo_push.poll():
                print("PATCH_SKIP undo_push")
                return
            assert push("Graph before")
            name = action("add", add)
            assert push("Graph after")
            if not ops.ed.undo.poll():
                print("PATCH_SKIP undo")
                pool.append(name)
                return
            assert action("undo", ops.ed.undo) == {"FINISHED"}
            assert name not in data.objects
            return
        if case in ("layer", "scene"):
            w = ctx.window
            if case == "layer":
                for key in (layer2, home):
                    action(case, lambda: setattr(w, "view_layer", ctx.scene.view_layers[key]))
                    assert ctx.view_layer.name == key
            else:
                for key in (other_name, primary):
                    action(case, lambda: setattr(w, "scene", data.scenes[key]))
                    assert ctx.scene.name == key
            return
        name = action("add", add)
        obj = data.objects[name]
        dest = data.objects[target]
        if case == "children":
            child = action("child", lambda: add(name))
            action(case, lambda: remove(name))
            assert data.objects[child].parent is None
            action("cleanup", lambda: remove(child))
            return
        if case == "mode":
            select(obj)
            if ops.object.mode_set.poll():
                for mode in ("EDIT", "OBJECT"):
                    assert action(case, lambda: ops.object.mode_set(mode=mode)) == {"FINISHED"}
            else:
                print("PATCH_SKIP mode")
        else:
            def mutate():
                if case == "parent":
                    obj.parent = dest
                elif case == "constraint":
                    obj.constraints.new("COPY_LOCATION").target = dest
                elif case == "modifier":
                    obj.modifiers.new("Target", "MIRROR").mirror_object = dest
                elif case == "move":
                    data.collections[right_name].objects.link(obj)
                    data.collections[left_name].objects.unlink(obj)
                elif case == "instance":
                    inst = data.objects.new("Graph Instance", None)
                    inst.instance_type = "COLLECTION"
                    inst.instance_collection = data.collections[left_name]
                    data.collections[right_name].objects.link(inst)
                    pool.append(inst.name)
                elif case == "driver":
                    driver = obj.driver_add("location", 2).driver
                    var = driver.variables.new()
                    var.targets[0].id = dest
                    var.targets[0].data_path = "location[0]"
                    driver.expression = var.name
                elif case == "property":
                    obj["target"] = dest
                else:
                    raise AssertionError(case)
                # Coalesce an eligible addition with an unrelated structural edit.
                return add()
            extra = action(case, mutate)
            action("cleanup", lambda: remove(extra))
            if case == "instance":
                action("cleanup", lambda: remove(pool.pop()))
        action("cleanup", lambda: remove(name))

    pool = []
    cases = ["add", "linked", "duplicate", "delete", "children", "parent", "constraint",
             "modifier", "move", "instance", "driver", "property", "layer", "scene", "mode", "undo"]
    for step, case in enumerate(cases + rng.choices(cases, k=opt.steps)):
        print("PATCH_STEP", opt.seed, step, case, flush=True)
        change(case)
    EDITS["replay"](bpy, opt)
    print("PATCH_DONE", opt.seed, flush=True)
    if opt.gui:
        ops.wm.quit_blender()


if __name__ == "__main__":
    if "--" in sys.argv:
        import bpy
        win = bpy.data.window_managers[0].windows[0]
        with bpy.context.temp_override(window=win, screen=win.screen):
            replay(bpy, options(sys.argv[sys.argv.index("--") + 1:]))
    else:
        args = options(sys.argv[1:])
        if not args.binary:
            raise SystemExit("Pass --binary /path/to/Mixar")
        run(args)
