# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Edit Mode operators that add a datablock: per-tab undo and redo around them.

Headless, inside a built bundle (run by test_undo_separate.py):

    MIXAR_PER_TAB_UNDO=1 Mixar --background --factory-startup --python <this>

Separate pushes a hidden memfile before its edit-mesh step, and only that
memfile knows the new object. The tab walk between two edit-mesh steps of one
object loaded no memfile: one undo kept the new object beside the restored
faces (doubled), and undo into Object Mode then redo to the end separated the
faces into no object (lost). Operators run with their own undo push, as a
click does. Prints one ``SEPU {json}`` line: check name -> what was seen, or
True when it is right.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bmesh  # noqa: E402
import bpy  # noqa: E402

import undo_lab_core as L  # noqa: E402

OUT = {}
bpy.context.preferences.edit.undo_steps = 128
MAIN = bpy.context.scene.name
for old in list(bpy.data.objects):
    bpy.data.objects.remove(old)
OTHER = bpy.data.scenes.new("Other_tab").name


def op(operator, **kw):
    with L._override_window():
        return operator("EXEC_DEFAULT", True, **kw)


def strip(name, at=0.0, materials=0):
    """Three loose quads in a row; with materials, the middle one has its own."""
    mesh = bpy.data.meshes.new(name + "_mesh")
    verts, faces = [], []
    for i in range(3):
        x, base = i * 3, len(verts)
        verts += [(x - 1, at - 1, 0), (x + 1, at - 1, 0), (x + 1, at + 1, 0), (x - 1, at + 1, 0)]
        faces.append((base, base + 1, base + 2, base + 3))
    mesh.from_pydata(verts, [], faces)
    for i in range(materials):
        mesh.materials.append(bpy.data.materials.new(f"{name}_mat{i}"))
    if materials:
        mesh.polygons[1].material_index = 1
    ob = bpy.data.objects.new(name, mesh)
    bpy.data.scenes[MAIN].collection.objects.link(ob)
    return ob


def faces(scene=None):
    """Object by object, the faces by the x of their middle (Edit Mode: the mesh being edited)."""
    out = {}
    for ob in bpy.data.scenes[scene or MAIN].objects:
        if ob.type != "MESH":
            continue
        if ob.mode == "EDIT":
            out[ob.name] = sorted(round(f.calc_center_median().x) for f in bmesh.from_edit_mesh(ob.data).faces)
        else:
            out[ob.name] = sorted(round(p.center.x) for p in ob.data.polygons)
    return out


def enter(names, pick=None):
    """Object Mode fixture step, then Edit Mode on `names` with the faces at x in `pick` selected."""
    scene = bpy.data.scenes[MAIN]
    for ob in scene.objects:
        ob.select_set(ob.name in names)
    scene.view_layers[0].objects.active = scene.objects[names[0]]
    L.push("fixture " + names[0])
    op(bpy.ops.object.mode_set, mode="EDIT")
    for name in names:
        mesh = scene.objects[name].data
        for f in bmesh.from_edit_mesh(mesh).faces:
            f.select_set(pick is None or round(f.calc_center_median().x) in pick)
        bmesh.update_edit_mesh(mesh)
    L.push("select " + names[0])


def mode(name):
    return bpy.data.scenes[MAIN].objects[name].mode


def leave(names):
    if mode(names[0]) == "EDIT":
        op(bpy.ops.object.mode_set, mode="OBJECT")
    for name in list(faces()):
        bpy.data.objects.remove(bpy.data.objects[name])
    L.push("cleared " + names[0])


def walk(label, names, whole, parts):
    """One undo, one redo, then back into Object Mode and forward by as many steps."""
    seen = faces()
    OUT[f"{label}: separated"] = seen == parts or seen
    L.press("undo")
    seen = faces()
    OUT[f"{label}: one undo leaves no doubled face"] = seen == whole or seen
    L.press("redo")
    seen = faces()
    OUT[f"{label}: one redo"] = seen == parts or seen
    steps = 0
    while mode(names[0]) == "EDIT" and steps < 8:
        L.press("undo")
        steps += 1
    seen = faces()
    OUT[f"{label}: back in Object Mode"] = (mode(names[0]) == "OBJECT" and seen == whole) or seen
    L.press("redo", steps)
    seen = faces()
    OUT[f"{label}: undo to Object Mode and redo loses no face"] = seen == parts or seen


def separate(label, kind, pick, parts, materials=0):
    strip("Three", materials=materials)
    enter(["Three"], pick)
    op(bpy.ops.mesh.separate, type=kind)
    walk(label, ["Three"], {"Three": [0, 3, 6]}, parts)
    leave(["Three"])


separate("selection", "SELECTED", [3], {"Three": [0, 6], "Three.001": [3]})
separate("loose parts", "LOOSE", None, {"Three": [0], "Three.001": [3], "Three.002": [6]})
separate("material", "MATERIAL", None, {"Three": [3], "Three.001": [0, 6]}, materials=2)

# Two objects in Edit Mode at once: each gets its own new object.
strip("Three")
strip("Far", at=10.0)
enter(["Three", "Far"], [3])
op(bpy.ops.mesh.separate, type="SELECTED")
walk("two objects", ["Three", "Far"], {"Three": [0, 3, 6], "Far": [0, 3, 6]},
     {"Three": [0, 6], "Far": [0, 6], "Three.001": [3], "Far.001": [3]})
leave(["Three", "Far"])

# Object-level data from Edit Mode with no new object: a vertex group, a material slot.
strip("Three")
enter(["Three"])


def object_level():
    ob = bpy.data.scenes[MAIN].objects["Three"]
    return [len(ob.vertex_groups), len(ob.material_slots)]


op(bpy.ops.object.vertex_group_add)
op(bpy.ops.object.material_slot_add)
OUT["vertex group and material slot: added"] = object_level() == [1, 1] or object_level()
L.press("undo", 2)
OUT["vertex group and material slot: undone"] = object_level() == [0, 0] or object_level()
L.press("redo", 2)
OUT["vertex group and material slot: redone"] = object_level() == [1, 1] or object_level()
leave(["Three"])

# Another tab pushes between two edit steps of this tab: this tab's undo leaves it alone.
strip("Three")
enter(["Three"], [3])
op(bpy.ops.transform.translate, value=(0, 0, 1))
L.win().scene = bpy.data.scenes[OTHER]
other_mesh = bpy.data.meshes.new("Guest_mesh")
bpy.data.scenes[OTHER].collection.objects.link(bpy.data.objects.new("Guest", other_mesh))
L.push("other tab adds Guest")
guest_uid = bpy.data.objects["Guest"].session_uid
L.win().scene = bpy.data.scenes[MAIN]
op(bpy.ops.transform.translate, value=(0, 0, 1))


def height():
    return round(max(v.co.z for v in bmesh.from_edit_mesh(bpy.data.scenes[MAIN].objects["Three"].data).verts))


def guest():
    ob = bpy.data.scenes[OTHER].objects.get("Guest")
    return ob is not None and ob.session_uid == guest_uid


stack = [(s["name"], s["tab_uid"] == bpy.data.scenes[MAIN].session_uid) for s in L.history()["steps"][:3]]
OUT["other tab: its step lies between"] = [own for _, own in stack] == [True, False, True] or stack
OUT["other tab: second move applied"] = height() == 2 or height()
L.press("undo")
OUT["other tab: undo takes back this tab's move only"] = (height() == 1 and guest()) or [height(), guest()]
L.press("redo")
OUT["other tab: redo"] = (height() == 2 and guest()) or [height(), guest()]
# Separate after the other tab's step: the walk loads this tab's state, the guest stays.
op(bpy.ops.mesh.separate, type="SELECTED")
L.press("undo")
OUT["guest tab: undo of Separate leaves no doubled face"] = (faces() == {"Three": [0, 3, 6]} and guest()) or [faces(), guest()]
L.press("redo")
OUT["guest tab: redo of Separate"] = (
    faces() == {"Three": [0, 6], "Three.001": [3]} and guest()) or [faces(), guest()]

print("SEPU " + json.dumps(OUT), flush=True)
bpy.ops.wm.quit_blender()
