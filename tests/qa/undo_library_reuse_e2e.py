#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windowed library undo, through the isolated QA server and actual Screen keymap."""

import os
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
sys.path.insert(0, str(Path(__file__).parent))
from lib import run_scenario
from undo_keyboard_e2e import KEYMAP
from undo_turn_fixture import output_dir, reset, write_results


COUNT = int(os.environ.get("QA_UNDO_STATIC_OBJECTS", "512"))
CASES = ("sculpt", "append", "add", "delete", "instance", "override", "material", "packed", "archive",
         "reader", "last_user", "reload", "other_tab")

SOURCE = """
mesh = bpy.data.meshes.new('QA Geometry')
mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
mesh.update()
mesh.materials.append(bpy.data.materials.new('QA Surface'))
item = bpy.data.objects.new('QA Payload', mesh)
item.location.x = 4
group = bpy.data.collections.new('QA Group')
group.objects.link(item)
bpy.data.libraries.write(path, {group})
result = True
"""

COMMON = """
import json
import os
w = drv.main_window()
wm = bpy.context.window_manager
assert wm.mixar_per_tab_undo
area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
s = w.scene

def push(name, scene=None):
    w.view_layer.update()
    assert wm.mixar_undo_push(name, scene=scene or s)

def library():
    if case == 'sculpt':
        return next(lib for lib in bpy.data.libraries
                    if 'essentials_brushes-mesh_sculpt' in lib.filepath)
    found = (lib for lib in bpy.data.libraries
             if not lib.is_archive and os.path.samefile(bpy.path.abspath(lib.filepath), path))
    # Appended data keeps no link, so a full read drops the unused library.
    return next(found, None) if case == 'append' else next(found)
"""

SETUP = """
s.name = 'QA Primary'
moving = next(o for o in s.objects if o.type == 'MESH')
moving.name = 'QA Moving'
moving.location.x = -2
for obj in w.view_layer.objects:
    obj.select_set(obj == moving, view_layer=w.view_layer)
w.view_layer.objects.active = moving
for i in range(count):
    obj = bpy.data.objects.new('Still%06d' % i, None)
    obj.empty_display_size = .05
    obj.location.z = -3
    s.collection.objects.link(obj)
push('QA seed')
if case == 'sculpt':
    with bpy.context.temp_override(window=w, area=area, region=region):
        for mode in ('SCULPT', 'OBJECT'):
            assert bpy.ops.object.mode_set(mode=mode) == {'FINISHED'}
            w.view_layer.update()
    assert moving.mode == 'OBJECT'
else:
    if case == 'packed':
        assert bpy.ops.wm.save_as_mainfile(filepath=host, thumbnail=False,
                                           check_existing=False) == {'FINISHED'}
    with bpy.data.libraries.load(path, link=case != 'append', pack=case == 'archive',
                                 relative=case == 'packed') as (_, to):
        if case == 'instance':
            to.collections = ['QA Group']
        elif case in ('material', 'packed', 'archive'):
            to.materials = ['QA Surface']
        else:
            to.objects = ['QA Payload']
    if case == 'instance':
        instance = bpy.data.objects.new('QA Instance', None)
        instance.instance_type = 'COLLECTION'
        instance.instance_collection = to.collections[0]
        instance.location.x = 1
        s.collection.objects.link(instance)
    elif case in ('material', 'packed', 'archive'):
        moving.data.materials.append(to.materials[0])
        if case == 'packed':
            assert bpy.ops.file.pack_libraries() == {'FINISHED'}
            assert library().packed_file
    elif case == 'other_tab':
        other = bpy.data.scenes.new('QA Other')
        other.collection.objects.link(to.objects[0])
        marker = bpy.data.objects.new('QA Foreign', None)
        other.collection.objects.link(marker)
        push('QA foreign seed', other)
    else:
        item = to.objects[0]
        s.collection.objects.link(item)
        if case == 'override':
            assert item.override_create(remap_local_usages=True)
if case == 'reader':
    camera = bpy.data.cameras.new('QA Reader')
    camera.sensor_width = 36
    s.collection.objects.link(bpy.data.objects.new('QA Reader', camera))
if case == 'delete':
    s.collection.objects.link(bpy.data.objects.new('QA Local', None))
push('QA prepared')
result = getattr(library(), 'name', None)
"""

STRUCTURAL = """
if case == 'add':
    s.collection.objects.link(bpy.data.objects.new('QA Local', None))
else:
    assert case == 'delete'
    bpy.data.objects.remove(s.objects['QA Local'], do_unlink=True)
push('QA structural')
result = True
"""

EDIT = """
if case == 'other_tab':
    bpy.data.objects['QA Foreign'].location.y = 6
    push('QA foreign move', bpy.data.scenes['QA Other'])
if case == 'last_user':
    item = s.objects['QA Payload']
    assert item.library == library() and item.users == 1
    s.collection.objects.unlink(item)
    assert item.users == 0
if case == 'reload':
    def key():
        item = s.objects['QA Payload']
        return (item.session_uid, item.as_pointer())
    old = key()
    with bpy.context.temp_override(window=w, area=area, region=region):
        library().reload()
    assert key() != old
bpy.data.objects['QA Moving'].location.x = 2
push('QA edit')
drv.move_to(w, region.x + region.width // 2, region.y + region.height // 2)
result = True
"""

# Reacquire every pointer after each operation. Store only JSON values across a walk.
STATE = """
assert s.name == 'QA Primary'
w.view_layer.update()
graph = w.view_layer.depsgraph
moving = s.objects['QA Moving']
assert moving.mode == 'OBJECT' and moving.library is None and moving.users == 1
assert moving.location.x == x and moving.evaluated_get(graph).matrix_world.translation.x == x
still = [o for o in s.objects if o.name.startswith('Still')]
assert len(still) == count
assert all(o.library is None and o.users == 1 and o.location.z == -3 for o in still)
assert still[-1].evaluated_get(graph).matrix_world.translation.z == -3
lib = library()
assert case == 'append' or (lib.library is None and not lib.is_missing)
def identity(item):
    ref = item.library
    if ref:
        assert ref == lib and not item.is_missing
    weak = item.library_weak_reference
    return [item.name, item.users, ref.name if ref else None, item.is_library_indirect,
            [weak.filepath, weak.id_name] if weak else None,
            [] if case == 'reload' else [item.session_uid, item.as_pointer()]]

items = [identity(o) for o in (lib, moving, moving.data) if o and (case != 'append' or o != lib)]
if case == 'reader':
    camera = s.objects['QA Reader'].data
    assert camera.sensor_width == 36
    items.append(identity(camera))
if case in ('add', 'delete'):
    assert ('QA Local' in s.objects) == ('QA Local' in bpy.data.objects) == (case == 'add')
    if case == 'add':
        assert s.objects['QA Local'].library is None and s.objects['QA Local'].users == 1
        items.append(identity(s.objects['QA Local']))
if case == 'sculpt':
    brushes = [o for o in bpy.data.brushes if o.library == lib]
    assert brushes
    items.extend(sorted(identity(o) for o in brushes))
elif case in ('material', 'packed', 'archive'):
    mat = moving.data.materials[-1]
    if case == 'archive':
        parent = lib
        lib = mat.library
        assert mat.is_linked_packed and lib.is_archive and lib.archive_parent_library == parent
        assert lib in list(parent.archive_libraries)
        items.append(identity(lib))
    assert mat.name == 'QA Surface' and mat.library == lib and mat.users == 1
    assert moving.evaluated_get(graph).data.materials[-1].original == mat
    items.append(identity(mat))
    if case == 'packed':
        import hashlib
        items.append(hashlib.sha256(lib.packed_file.data).hexdigest())
else:
    source = next(o for o in bpy.data.objects if o.name == 'QA Payload'
                  and (o.library == lib if case != 'append' else o.library is None))
    assert source.data.name == 'QA Geometry' and source.data.library == source.library
    assert source.location.x == 4
    mat = source.data.materials[0]
    assert mat.name == 'QA Surface' and mat.library == source.library
    items.extend(identity(o) for o in (source, source.data, mat))
    if case == 'instance':
        inst = s.objects['QA Instance']
        group = inst.instance_collection
        assert inst.library is None and group.name == 'QA Group' and group.library == lib
        assert group.objects['QA Payload'] == source
        assert inst.evaluated_get(graph).matrix_world.translation.x == 1
        assert any(i.is_instance and i.object.original == source and
                   i.matrix_world.translation.x == 5 for i in graph.object_instances)
        items.extend([identity(group), identity(inst)])
    elif case == 'other_tab':
        other = bpy.data.scenes['QA Other']
        assert 'QA Payload' not in s.objects and other.objects['QA Payload'] == source
        assert source.users == 1
        with bpy.context.temp_override(scene=other, view_layer=other.view_layers[0]):
            other_graph = bpy.context.evaluated_depsgraph_get()
            assert source.evaluated_get(other_graph).matrix_world.translation.x == 4
            marker = other.objects['QA Foreign']
            assert marker.evaluated_get(other_graph).matrix_world.translation.y == foreign_y
    elif case == 'last_user' and x >= 2:
        assert 'QA Payload' not in s.objects and source.users == 0
    else:
        if case == 'override':
            item = next(o for o in s.objects if o.override_library)
            assert item.library is None and item.override_library.reference == source
            items.append(identity(item))
        else:
            item = s.objects['QA Payload']
            assert item == source and item.users == 1
        assert item.evaluated_get(graph).matrix_world.translation.x == 4
        if case == 'append':
            assert source.library is None and mat.library_weak_reference
            assert mat.library_weak_reference.id_name == 'MAQA Surface'
steps = json.loads(wm.mixar_undo_history)['steps']
result = {'data': items, 'step': next(row for row in steps if row['cursor'])}
"""


def run(qa):
    assert COUNT > 0
    out = output_dir("undo-library-reuse")
    rows = []
    reset(qa)
    path = str((out / f"source-{uuid4().hex}.blend").resolve())
    host = str((out / f"host-{uuid4().hex}.mixar").resolve())
    qa.eval(f"path={path!r}\n" + SOURCE)
    for case in CASES:
        reset(qa)
        qa.cmd("dismiss_chat")
        prefix = f"case={case!r}\npath={path!r}\nhost={host!r}\ncount={COUNT}\n" + COMMON
        qa.eval(prefix + SETUP)
        bindings = qa.eval(KEYMAP)
        def press(op, condition):
            window = qa.eval("result=drv.main_window().as_pointer()")
            qa.press("Z", window=window, **bindings["ed." + op])
            qa.wait(condition, timeout=45)

        def record(label, state):
            rows.append(dict(case=case, op=label, **state))
            write_results(out, rows)
            qa.snap(str(out / f"{case}-{label}.png"))

        if case in ("add", "delete", "append"):
            if case != "append":
                qa.eval(prefix + STRUCTURAL)
            qa.eval(prefix + "drv.move_to(w, region.x + region.width // 2, "
                             "region.y + region.height // 2)\nresult = True")
            for op in ("undo", "redo"):
                if case == "append":
                    condition = f"('QA Payload' in drv.main_window().scene.objects) == {op == 'redo'}"
                else:
                    present = (case == "add") == (op == "redo")
                    condition = f"('QA Local' in bpy.data.objects) == {present}"
                press(op, condition)
                step = qa.eval(prefix + """
w.view_layer.update()
assert s.objects['QA Moving'].location.x == -2
if case != 'append':
    assert s.objects['QA Payload'].library == library()
    assert ('QA Local' in bpy.data.objects) == ('QA Local' in s.objects)
result = next(row for row in json.loads(wm.mixar_undo_history)['steps'] if row['cursor'])
""")
                record("cross-" + op, {"step": step})
                if case != "append":
                    assert step["name"] == ("QA prepared" if op == "undo" else "QA structural")
                    assert step["live_batch"] and step["last_reused"] >= COUNT, step

        def state(x, y=6):
            return qa.eval(prefix + f"x={x}\nforeign_y={y}\n" + STATE)

        def moves(before, after, start, end):
            # A background write to the live Scene (sign-in, render device) is an unpushed
            # change, which the next walk has to restore. Each may cost one reread.
            slow = []
            for index, (op, x, expected) in enumerate(
                    (("undo", start, before), ("redo", end, after)) * 4):
                press(op, f"bpy.data.objects['QA Moving'].location.x == {x}")
                actual = state(x)
                record(f"move-{index}-{op}", actual)
                step = actual["step"]
                assert step["name"] == expected["step"]["name"], step
                assert actual["data"] == expected["data"], (case, op, actual, expected)
                if not index and case == "reader":
                    assert step["declined"] and not step["live_batch"], step
                    assert step["read_types"].get("CA") and step["read_types"].get("SC"), step
                assert not index or step["last_reused"] >= COUNT, step
                if step["declined"] or step["last_reread"] or not step["translation_in_place"]:
                    slow.append((index, step))
            assert len(slow) <= 2 and all(index < 4 for index, _ in slow), slow

        qa.eval(prefix + "push('QA baseline')\nresult = True")
        before = state(-2, 0)
        qa.eval(prefix + EDIT)
        after = state(2)
        assert before["step"]["name"] == "QA baseline" and after["step"]["name"] == "QA edit"
        qa.snap(str(out / f"{case}-before.png"))
        if case == "reader":
            # An unpushed sensor edit requires a regular read of the first destination.
            qa.eval(prefix + "s.objects['QA Reader'].data.sensor_width = 55\n"
                             "w.view_layer.update()\nresult = True")
        if case not in ("last_user", "reload"):
            moves(before, after, -2, 2)
            continue
        for op, x, expected in (("undo", -2, before), ("redo", 2, after)):
            press(op, f"bpy.data.objects['QA Moving'].location.x == {x}")
            actual = state(x)
            record("cross-" + op, actual)
            step = actual["step"]
            assert step["name"] == expected["step"]["name"], step
            assert actual["data"] == expected["data"], (case, op, actual, expected)
            if case == "last_user" or op == "undo":
                assert step["declined"] and not step["translation_in_place"], step
                assert not step["live_batch"] and step["last_reread"] > 0, step
        qa.eval(prefix + "push('QA settled')\nresult = True")
        settled = state(2)
        qa.eval(prefix + "s.objects['QA Moving'].location.x = 3\npush('QA plain')\nresult = True")
        moves(settled, state(3), 2, 3)
    return {"cases": rows, "backend_turns": 0}


if __name__ == "__main__":
    run_scenario("undo_library_reuse_e2e", run)
