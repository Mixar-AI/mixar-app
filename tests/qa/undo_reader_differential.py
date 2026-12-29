# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Isolated paired replays for undo_coverage_e2e.py --review. Reacquire RNA handles after each walk."""

from contextlib import contextmanager
import hashlib
import json
import os
import random
import traceback


@contextmanager
def environment(**values):
    old = {key: os.getenv(key) for key in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def silent_edits(api, seed):
    """Only ordinary RNA assignments. No update_tag, push, notifier or explicit flush."""
    rng = random.Random(seed)
    data = api.bpy.data
    choices = [
        (data.materials["Paint"], 'use_fake_user', True),
        (data.materials["Second"], 'roughness', rng.random()),
        (api.window().scene.unit_settings, 'scale_length', rng.uniform(2, 10)),
        (data.objects["Subject"].modifiers[0], 'width', rng.uniform(.1, .4)),
        (data.objects["Other"].constraints[0], 'influence', rng.random()),
        (data.objects["Lamp"].data, 'energy', rng.uniform(50, 200)),
        (data.objects["Camera"].data, 'lens', rng.uniform(60, 100)),
        (api.socket(), 'default_value', rng.random()),
        (api.window().scene.render, 'resolution_x', rng.randrange(100, 1500)),
    ]
    for obj in rng.sample(sorted(api.window().scene.objects, key=lambda o: o.name), 3):
        choices.append((obj, 'hide_render', not obj.hide_render))
    for dst, attr, value in rng.sample(choices, rng.randrange(2, 7)):
        setattr(dst, attr, value)


def state(api):
    data = api.bpy.data
    rig = data.objects.get("Rig")
    tabs = {}
    for scene in data.scenes:
        population = []
        for obj in scene.objects:
            population.append((obj.name, obj.type, obj.mode, getattr(obj.data, "name", ""),
                               list(obj.location), list(obj.scale), obj.hide_render, obj.hide_viewport,
                               getattr(obj.parent, "name", ""), obj.get("generation")))
        tabs[scene.name] = dict(
            population=hashlib.sha256(json.dumps(sorted(population)).encode()).hexdigest(),
            scale=scene.unit_settings.scale_length, width=scene.render.resolution_x,
            active=getattr(scene.view_layers[0].objects.active, "name", None))
    modes = {}
    for obj in data.objects:
        if not obj.name.startswith("Mode_"):
            continue
        mesh = obj.data
        if obj.mode == 'EDIT':
            import bmesh
            coords = [tuple(v.co) for v in bmesh.from_edit_mesh(mesh).verts]
        else:
            coords = [tuple(v.co) for v in mesh.vertices]
        mask = mesh.attributes.get(".sculpt_mask")
        colors = mesh.color_attributes.get("TestColor")
        modes[obj.name] = dict(mode=obj.mode, coords=sorted(coords),
                               mask=[v.value for v in mask.data] if mask else [],
                               color=[list(v.color) for v in colors.data] if colors else [])
        if obj.name == "Mode_Image":
            modes[obj.name]["rgba"] = list(data.images["ModePixels"].pixels[:4])
    linked = sorted((o.name, o.type, tuple(o.location), o.users, o.override_library is not None)
                    for o in data.objects if o.library or o.override_library)
    value = dict(main=api.snapshot(), tabs=tabs, modes=modes, linked=linked,
                 color_space=data.colorspace.working_space,
                 light=list(data.objects["Lamp"].data.color),
                 bone=rig.pose.bones["Bone"].get("stretch") if rig else None,
                 materials=sorted((m.name, m.use_fake_user, m.users, m.roughness)
                                  for m in data.materials))
    return json.loads(json.dumps(value, allow_nan=False))


def setup_rig(api):
    bpy = api.bpy
    arm = bpy.data.armatures.new("Bones")
    rig = bpy.data.objects.new("Rig", arm)
    api.window().scene.collection.objects.link(rig)
    api.window().view_layer.update()
    api.window().view_layer.objects.active = rig
    rig.select_set(True)
    api.operator(bpy.ops.object.mode_set, mode='EDIT')
    bone = arm.edit_bones.new("Bone")
    bone.tail = (0, 0, 1)
    api.operator(bpy.ops.object.mode_set, mode='OBJECT')
    rig.pose.bones["Bone"]["stretch"] = 1
    rig.select_set(False)
    api.window().view_layer.objects.active = bpy.data.objects["Subject"]


def walk(api, direction):
    api.operator(getattr(api.bpy.ops.ed, direction))
    api.window().view_layer.update()
    if hasattr(api, "work"):
        row = api.history()
        types = row["read_types"]
        api.work.append((direction, row["name"], types, row["declined"], row["live_batch"]))
        print(f"UNDO_REVIEW_WALK {direction} {row['name']} {types} "
              f"batch={row['live_batch']} reason={row['declined']}", flush=True)
        assert sum(types.values()) == row["last_reread"], row


def pair(api, case, seed):
    bpy = api.bpy
    data = bpy.data
    if case.startswith("bone"):
        setup_rig(api)
    elif case == "units":
        api.window().scene.camera = None
        api.window().scene.render.resolution_x = 100
        api.window().scene.unit_settings.scale_length = 1
    elif case == "fake_user":
        data.materials["Paint"].use_fake_user = False
    elif case == "linked_reload":
        library = api.path.with_name("linked.blend")
        src = data.objects.new("ReloadMe", None)
        data.libraries.write(str(library), {src}, fake_user=True)
        data.objects.remove(src)
        with data.libraries.load(str(library), link=True) as (_, loaded):
            loaded.objects = ["ReloadMe"]
        linked = loaded.objects[0]
        api.window().scene.collection.objects.link(linked)
        linked.override_create(remap_local_usages=True)
    api.push("review baseline")
    before = state(api)
    if case == "color":
        # Suppress the operator's automatic push. RGB and GLOB belong to one step.
        w = api.window()
        target = "ACEScg" if before['color_space'] != "ACEScg" else "Linear Rec.709"
        with bpy.context.temp_override(window=w, screen=w.screen):
            result = bpy.ops.wm.set_working_color_space(
                'EXEC_DEFAULT', False, working_space=target, convert_colors=False)
        assert result == {'FINISHED'} and data.colorspace.working_space == target
        data.objects["Lamp"].data.color = (.25, .5, .75)
    else:
        data.objects["Other"].location.z += 3
        if case == "bone_reader":
            api.window().scene.unit_settings.scale_length = 5
    api.push("review edit")
    after = state(api)
    assert before != after
    if case == "linked_reload":
        data.libraries[0].reload()
        api.window().view_layer.update()
    if case == "failure":
        with environment(MIXAR_UNDO_FAIL_DECODE="1"):
            failed_walk(api, "undo", after)
    outcomes = {}
    for index, (op, expected) in enumerate((("undo", before), ("redo", after))):
        if case.startswith("bone"):
            data.objects["Rig"].pose.bones["Bone"]["stretch"] = 7
        elif case == "units":
            api.window().scene.unit_settings.scale_length = 10
            api.window().scene.render.resolution_x = 1920
            api.window().view_layer.update()
        elif case == "fake_user":
            data.materials["Paint"].use_fake_user = True
            assert data.materials["Paint"].users == 2
        elif case.startswith("silent"):
            silent_edits(api, seed * 2 + index)
        if case == "failure" and index:
            with environment(MIXAR_UNDO_FAIL_DECODE="1"):
                failed_walk(api, op, expected=before)
        walk(api, op)
        got = outcomes[op] = state(api)
        assert expected == got, (case, op, {k: (expected[k], got[k]) for k in got
                                          if expected[k] != got[k]})
        if case == "color":
            assert not api.history()["translation_in_place"]
    return outcomes


def failed_walk(api, op, expected):
    w = api.window()
    cursor = api.history()["index"]
    with api.bpy.context.temp_override(window=w, screen=w.screen):
        result = getattr(api.bpy.ops.ed, op)()
    assert result == {'CANCELLED'} and api.history()["index"] == cursor
    assert state(api) == expected


def tabs(api, case):
    data, ops = api.bpy.data, api.bpy.ops
    outcomes = {}

    def show(name):
        api.show(data.scenes[name])

    def checkpoint(label):
        api.window().view_layer.update()
        assert data.window_managers[0].mixar_undo_push(label, scene=api.window().scene)

    def record(label):
        # Sample all tabs, including unflushed BMesh, from freshly resolved owners.
        show("Main")
        outcomes[label] = state(api)

    names = ['Edit', 'Sculpt', 'Paint', 'Image'] if case == 'modes' else ['Reserve', 'Dead']
    if case == "pending_mode":
        names = ["Sculpt"]
    for name in names:
        tab = data.scenes.new(name)
        mesh = data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        mesh.update()
        ob = data.objects.new("Mode_" + name, mesh)
        tab.collection.objects.link(ob)
        if name == "Image":
            image = data.images.new("ModePixels", width=8, height=8)
            material = data.materials.new("ImageMaterial")
            mesh.materials.append(material)
            material.node_tree.nodes.new("ShaderNodeTexImage").image = image
            assert len(image.pixels) == 256
        if name == "Paint":
            attr = mesh.color_attributes.new(name="TestColor", type="FLOAT_COLOR", domain="POINT")
            mesh.color_attributes.active_color = attr
            for element in attr.data:
                element.color = (0.123, 0.456, 0.789, 1)
        show(name)
        api.window().view_layer.objects.active = ob
        ob.select_set(True, view_layer=api.window().view_layer)
    show("Main")
    api.push("interleaved base")
    for name in names:
        show(name)
        checkpoint(name + " base")
    if case == "pending_mode":
        api.operator(ops.object.mode_set, mode='SCULPT')
        w = api.window()
        with api.bpy.context.temp_override(window=w, screen=w.screen):
            # Script execution without undo=True can leave a step_init.
            assert ops.paint.mask_flood_fill('EXEC_DEFAULT', False, value=.375) == {'FINISHED'}
        record("painted")
        data.objects["Subject"].location.z += 1
        checkpoint("foreign after pending sculpt")
        rows = json.loads(data.window_managers[0].mixar_undo_history)["steps"]
        assert rows[0]["name"] == "foreign after pending sculpt"
        stroke = next(row for row in rows if row["type"] == "SCULPT")
        for name, row in (("Sculpt", stroke), ("Main", rows[0])):
            assert row["tab_uid"] == row["author_uid"] == data.scenes[name].session_uid, row
        painted = outcomes["painted"]["modes"]["Mode_Sculpt"]["mask"]
        assert painted and all(v == .375 for v in painted)
        for name in ("Main", "Sculpt"):
            for direction in ("undo", "redo"):
                show(name)
                walk(api, direction)
                label = name + direction
                record(label)
                mask = outcomes[label]["modes"]["Mode_Sculpt"]["mask"]
                if label == "Sculptundo":
                    assert not any(mask), mask
                else:
                    assert mask == painted, (label, mask)
                assert data.objects["Subject"].location.z == int(label != "Mainundo")
    elif case == "modes":
        for name, mode in zip(names, ('EDIT', 'SCULPT', 'VERTEX_PAINT', 'IMAGE')):
            show(name)
            if mode != 'IMAGE':
                api.operator(ops.object.mode_set, mode=mode)
            if mode == 'IMAGE':
                # IMAGE_OT_invert uses ED_image_undo_push_begin_with_image and _end.
                w = api.window()
                area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
                area.type = 'IMAGE_EDITOR'
                try:
                    area.spaces.active.image = data.images["ModePixels"]
                    region = next(r for r in area.regions if r.type == 'WINDOW')
                    with api.bpy.context.temp_override(window=w, screen=w.screen,
                                                       area=area, region=region):
                        assert ops.image.invert(invert_r=True) == {'FINISHED'}
                finally:
                    area.type = 'VIEW_3D'
            elif mode == 'EDIT':
                import bmesh
                api.push("edit before")
                mesh = data.objects["Mode_Edit"].data
                bm = bmesh.from_edit_mesh(mesh)
                next(iter(bm.verts)).co.z += 4
                bmesh.update_edit_mesh(mesh)
                api.push("edit after")
            else:
                w = api.window()
                with api.bpy.context.temp_override(window=w, screen=w.screen):
                    if mode == 'SCULPT':
                        assert ops.paint.mask_flood_fill('EXEC_DEFAULT', True, value=.625) == {'FINISHED'}
                    else:
                        assert ops.paint.vertex_color_set('EXEC_DEFAULT', True) == {'FINISHED'}
            record(name + " changed")
            data.objects["Subject"].location.z += 1
            checkpoint("object after " + name)
        # Leave a new BMesh delta unflushed while walking a different tab.
        import bmesh
        pending = data.objects["Mode_Edit"].data
        assert data.objects["Mode_Edit"].mode == 'EDIT'
        next(iter(bmesh.from_edit_mesh(pending).verts)).co.x += 2
        bmesh.update_edit_mesh(pending)
        record("unflushed")
        for name in reversed(names):
            show("Main")
            walk(api, "undo")
            record(name + " main undo")
            show(name)
            walk(api, "undo")
            record(name + " undo")
            show(name)
            walk(api, "redo")
            record(name + " redo")
            key = "Mode_" + name
            a, b, c = (outcomes[name + suffix]["modes"][key]
                       for suffix in (" main undo", " undo", " redo"))
            assert a != b and outcomes[name + " changed"]["modes"][key] == c, (name, a, b, c)
            if name != "Edit":
                assert outcomes["unflushed"]["modes"]["Mode_Edit"] == (
                    outcomes[name + " redo"]["modes"]["Mode_Edit"])
    else:
        show("Dead")
        data.objects["Mode_Dead"].location.z = 1
        checkpoint("closed tab edit")
        walk(api, "undo")
        show("Main")
        dead = data.scenes["Dead"].session_uid
        data.scenes.remove(data.scenes["Dead"])
        settings = api.bpy.context.preferences.edit
        old = settings.undo_steps
        try:
            settings.undo_steps = 8
            for i in range(14):
                for name, ob in (("Main", "Subject"), ("Reserve", "Mode_Reserve")):
                    show(name)
                    data.objects[ob].location.z = i + 1
                    api.push(f"{name} prune {i}")
        finally:
            settings.undo_steps = old
        rows = json.loads(data.window_managers[0].mixar_undo_history)['steps']
        assert not any(row['tab_uid'] == dead for row in rows)
        assert 0 < sum(" prune " in row["name"] for row in rows) < 28, rows
        for op in ('undo', 'redo'):
            for name in ("Reserve", "Main"):
                show(name)
                walk(api, op)
                record(name + op)
    return outcomes


def relocated_slots(api):
    """A resurrected owner, an unrelated walk and two unpushed writes."""
    data = api.bpy.data
    mesh = data.meshes.new("Witness")
    mesh.materials.append(data.materials["Paint"])
    obj = data.objects.new("Witness", mesh)
    api.window().scene.collection.objects.link(obj)
    api.push("slots baseline")
    data.objects["Subject"].location.x += 2
    api.push("slots move")
    data.objects.remove(obj, do_unlink=True)
    data.meshes.remove(mesh)
    api.push("slots removed")
    outcomes = []
    for i, op in enumerate(("undo", "undo", "redo", "undo")):
        if i == 2:
            try:
                data.meshes["Witness"].materials[0] = data.materials["Second"]
                raise RuntimeError("script failed before push")
            except RuntimeError as error:
                assert str(error) == "script failed before push"
        if i == 3:
            # Force a swap at a surviving ID address. Only use the held
            # handle to assert invalidation, then reacquire the mesh.
            held = data.meshes["Witness"]
            held.vertices.add(1)
        walk(api, op)
        if i == 3:
            try:
                _ = held.name
            except ReferenceError:
                pass
            else:
                raise AssertionError("swapped mesh RNA handle survived")
        restored = data.objects["Witness"].data
        assert not len(restored.vertices) and restored.materials[0].name == "Paint"
        outcomes.append(state(api))
    return outcomes


def rebind(api):
    data = api.bpy.data
    obj = data.objects.new("Recycled", None)
    api.window().scene.collection.objects.link(obj)
    obj["generation"] = 0
    old = obj.as_pointer()
    api.push("old allocation")
    data.objects.remove(obj, do_unlink=True)
    for i in range(1, 513):
        candidate = data.objects.new("Replacement", None)
        if candidate.as_pointer() == old or i == 512:
            break
        data.objects.remove(candidate)
    recycled = candidate.as_pointer() == old
    print(f"UNDO_REVIEW allocator_reuse={int(recycled)}", flush=True)
    # Allocator reuse is nondeterministic. Native fixtures force the collision.
    candidate["generation"] = 1
    api.window().scene.collection.objects.link(candidate)
    api.push("replace allocation")
    result = {}
    for op, expected in (("undo", "Recycled"), ("redo", "Replacement")):
        walk(api, op)
        assert data.objects[expected].get("generation") == int(op == 'redo')
        result[op] = state(api)
    return result


def run(api, path, out, seed):
    api.path = path
    cases = ("color", "bone", "bone_reader", "units", "fake_user", "failure", "rebind",
             "linked_reload", "prune", "modes", *(f"silent{i}" for i in range(8)), "pending_mode",
             "relocated_slots")
    results = {}
    for i, case in enumerate(cases):
        row = results[case] = {}
        try:
            for reference, label in (("1", "reader"), ("0", "candidate")):
                print(f"UNDO_REVIEW {case} {label}", flush=True)
                with environment(MIXAR_UNDO_REFERENCE=reference, MIXAR_UNDO_SERIAL=reference):
                    # load_ui=False carries live screens, their editor pins and
                    # linked/paint users across opens. Never let a previous
                    # replay decide whether this case has a library or mode barrier.
                    assert api.bpy.ops.wm.read_factory_settings(use_empty=True) == {'FINISHED'}
                    assert api.bpy.ops.wm.open_mainfile(
                        filepath=str(path), load_ui=False) == {'FINISHED'}
                    api.work = row[label + "_work"] = []
                    assert not api.bpy.data.libraries, (case, label, list(api.bpy.data.libraries))
                    assert all(o.mode == 'OBJECT' for o in api.bpy.data.objects)
                    if case in ("prune", "modes", "pending_mode"):
                        row[label] = tabs(api, case)
                    elif case == "relocated_slots":
                        row[label] = relocated_slots(api)
                    elif case == "rebind":
                        row[label] = rebind(api)
                    else:
                        row[label] = pair(api, case, seed + i)
            assert row["reader"] == row["candidate"], case
            if case == "relocated_slots":
                work = row["candidate_work"]
                assert work[1][2].get("ME", 0) == 0, work
                assert work[3][2].get("ME") == 1, work
            if case in {"bone", "bone_reader", "fake_user", "units", "rebind"} or case.startswith("silent"):
                allowed = {"SC", "OB"}
                if case.startswith("silent"):
                    allowed.update(("MA", "LA", "CA"))
                if case == "fake_user":
                    allowed.add("MA")
                for _, name, counts, reason, batch in row["candidate_work"]:
                    assert set(counts) <= allowed, (case, name, allowed, counts, reason, batch)
        except Exception:
            row["error"] = traceback.format_exc()
            print(row["error"], flush=True)
        (out / 'review.json').write_text(json.dumps(results, indent=2))
    if any("error" in row for row in results.values()):
        raise RuntimeError(f"Undo differential failed. See {out / 'review.json'}")


def presses(api, path, out):
    import runpy
    suite = runpy.run_path(str(api.Path(__file__).with_name("undo_press_cases.py")))
    results = {}
    for shape in ("linked", "linked_single", "packed", "shared", "local"):
        fixture = suite["fixture"](api, path, shape)
        for reference in ("1", "0"):
            with environment(MIXAR_UNDO_REFERENCE=reference, MIXAR_UNDO_SERIAL=reference):
                suite["reopen"](api, fixture)
                rows, work = suite["walk"](api, shape, reference == "0")
            if reference == "1":
                expected = rows
            else:
                results[shape] = work
                (out / "presses.json").write_text(api.json.dumps(results, indent=2))
                assert len(rows) == len(expected)
                for i, (left, right) in enumerate(zip(expected, rows)):
                    for key in left.keys() | right.keys():
                        assert left[key] == right[key], (shape, i, key, left[key], right[key])
                suite["check_work"](work)
    print("UNDO_PRESSES_OK", flush=True)
