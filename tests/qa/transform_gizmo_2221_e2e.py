# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Drive the Move handle in an isolated, disposable QA profile (#2221).

Extract the platform release of ksami/QRemeshify 1.1.0 into /tmp/gizmo2221
on the QA host (or install QRemeshify in its Python path). The scenario
requires the actual add-on. It modifies the scene and orbit preferences.
"""

import json
import os
from pathlib import Path
import sys
from textwrap import indent

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import QA

qa = QA()
out = Path(os.environ["QA_SCENARIO_OUT"])
context = """
import bmesh
from mathutils import Matrix, Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d
w = drv.main_window()
a = max((a for a in w.screen.areas if a.type == 'VIEW_3D'), key=lambda a:a.width*a.height)
r = next(r for r in a.regions if r.type == 'WINDOW')
s = a.spaces.active
v = s.region_3d
c = bpy.context
with c.temp_override(window=w, area=a, region=r):
    o = c.active_object
"""


def view(code):
    return qa.eval(context + indent(code, "    "))


def setup():
    out.mkdir(parents=True, exist_ok=True)
    qa.dismiss_splash()
    view("""
if o and o.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.select_all(action='DESELECT')
bpy.ops.mesh.primitive_cube_add(size=2, location=(0,0,0))
c.active_object.name = 'QA2221'
s.show_gizmo = s.show_gizmo_tool = True
s.overlay.show_axis_x = s.overlay.show_axis_y = False
s.overlay.show_floor = s.overlay.show_cursor = False
s.shading.type = 'SOLID'
v.view_perspective = 'ORTHO'
v.view_rotation = (1,0,0,0)
v.view_location = (0,0,0)
v.view_distance = 5
c.scene.tool_settings.transform_pivot_point = 'MEDIAN_POINT'
c.scene.tool_settings.use_snap = False
c.scene.transform_orientation_slots[0].type = 'GLOBAL'
assert 'FINISHED' in bpy.ops.wm.tool_set_by_id(name='builtin.move')
a.tag_redraw()
""")


STATE = """
edit = o.mode == 'EDIT'
if edit:
    bm = bmesh.from_edit_mesh(o.data)
    n = len(bm.verts)
    count = o.data.total_vert_sel
    faces = len(bm.faces)
    pos = o.matrix_world @ next(iter(bm.verts)).co
else:
    n = len(o.data.vertices)
    count = len(c.selected_objects)
    faces = len(o.data.polygons)
    pos = o.location
tool = w.workspace.tools.from_space_view3d_mode(c.mode, create=False)
result = dict(obj=o.name, mode=c.mode, tool=tool.idname if tool else None,
              selected=count, active_selected=o.select_get(), vertices=n, faces=faces,
              gizmos=s.show_gizmo, tool_gizmos=s.show_gizmo_tool, position=list(pos))
"""


def check(label, edit=False, visible=True, faces=None):
    path = str(out / (label + ".png"))
    qa.snap(path)
    st = view(STATE)
    print(label, st, flush=True)
    assert st["obj"].startswith("QA2221") and st["active_selected"], st
    assert st["mode"] == ("EDIT_MESH" if edit else "OBJECT"), st
    assert st["selected"] == (st["vertices"] if edit else 1), st
    assert st["tool"] == "builtin.move" and st["tool_gizmos"], st
    assert st["gizmos"] == visible and (faces is None or st["faces"] == faces), st

    # All fixtures are centered on world zero before each drag. Locate the
    # actual red X shaft on the projected horizontal through the median.
    hit = view(f"""
from qa_vision import _load_pixels
import numpy as np
px = _load_pixels({path!r})
scale = px.shape[1] / w.width
p = location_3d_to_region_2d(r, v, Vector((0,0,0)))
x, y = round((r.x+p.x)*scale), round((r.y+p.y)*scale)
strip = px[y-3:y+4, x+10:x+220, :3]
red, green, blue = strip.transpose(2,0,1)
mask = (red > .48) & (red > green+.11) & (red > blue+.13)
cols = np.flatnonzero(mask.any(axis=0))
result = [len(cols), round((x+10+int(cols[len(cols)//2]))/scale) if len(cols) else 0,
          round(y/scale)]
""")
    width, x, y = hit
    assert (width >= 10) == visible, (label, "red X shaft columns", width, st)
    if not visible:
        return
    qa.cmd("drag", **{"from": dict(x=x, y=y), "to": dict(x=x + 54, y=y + 42)})
    after = view(STATE)
    delta = [b - a for a, b in zip(st["position"], after["position"])]
    qa.snap(str(out / (label + "_drag.png")))
    assert delta[0] > 0.01 and max(map(abs, delta[1:])) < 0.002, (label, delta, after)
    assert all(after[k] == st[k] for k in st if k != "position"), after


def exercise():
    check("cube", faces=6)
    view("""
o.location.x = 0
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
assert 'FINISHED' in bpy.ops.mesh.subdivide(number_cuts=99)
bpy.ops.object.mode_set(mode='OBJECT')
""")
    check("dense_object", faces=60000)
    view("""
o.location.x = 0
c.view_layer.update()
import sys
if '/tmp/gizmo2221' not in sys.path:
    sys.path.append('/tmp/gizmo2221')
import QRemeshify
assert QRemeshify.bl_info["version"] == (1,1,0)
if not hasattr(bpy.types.Scene, "quadwild_props"):
    QRemeshify.register()
assert 'FINISHED' in bpy.ops.qremeshify.remesh()
assert c.active_object != o and o.hide_get()
assert 'Remeshed' in c.active_object.name and len(c.active_object.data.polygons) > 0
""")
    check("qremeshify_110")
    view("""
o.location.x = 0
o.data.remesh_voxel_size = .08
assert 'FINISHED' in bpy.ops.object.voxel_remesh()
assert 6 < len(o.data.polygons) < 60000
""")
    check("voxel_remesh")
    view("""
o.location.x = 0
s.show_gizmo = False
""")
    check("hidden", visible=False)
    view("s.show_gizmo = True")
    check("restored")

    # Same visible cube, distant object origin. Only the subdivision changes
    # between the last two eligibility checks.
    view("""
o.hide_set(True)
bpy.ops.mesh.primitive_cube_add(size=2, location=(-12345,0,0))
cube = c.active_object
cube.name = 'QA2221_offset'
cube.data.transform(Matrix.Translation((12345,0,0)))
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
assert 'FINISHED' in bpy.ops.wm.tool_set_by_id(name='builtin.move')
""")
    check("sparse_edit", edit=True, faces=6)
    view("""
bm = bmesh.from_edit_mesh(o.data)
dx = 12345 - sum(p.co.x for p in bm.verts)/len(bm.verts)
bmesh.ops.translate(bm, verts=list(bm.verts), vec=(dx,0,0))
bmesh.update_edit_mesh(o.data)
""")
    qa.snap(str(out / "before_subdivide.png"))
    view("""
assert 'FINISHED' in bpy.ops.mesh.subdivide(number_cuts=99)
bpy.ops.mesh.select_all(action='SELECT')
""")
    check("dense_edit", edit=True, faces=60000)


def check_pivot(label, code):
    state = qa.eval(
        """
from mathutils import Vector
w=drv.main_window()
a=max((a for a in w.screen.areas if a.type=='VIEW_3D'),key=lambda a:a.width*a.height)
r=next(r for r in a.regions if r.type=='WINDOW')
v=a.spaces.active.region_3d
c=bpy.context
with c.temp_override(window=w,area=a,region=r):
    if c.mode!='OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for prior in list(c.visible_objects):
        prior.hide_set(True)
    bpy.ops.object.select_all(action='DESELECT')
    v.view_perspective='ORTHO'
    v.view_rotation=(1,0,0,0)
    v.view_distance=5
    v.view_location=(0,0,0)
    a.spaces.active.show_gizmo=True
    a.spaces.active.show_gizmo_tool=True
    c.scene.tool_settings.transform_pivot_point='MEDIAN_POINT'
"""
        + indent(code, "    ")
        + """
    assert 'FINISHED' in bpy.ops.wm.tool_set_by_id(name='builtin.move')
    a.tag_redraw()
    result=[c.mode,[ob.name for ob in c.selected_objects],list(v.view_location)]
"""
    )
    print(label, state, flush=True)
    if label == "translated":
        assert abs(state[2][0] - 10) < 0.001 and abs(state[2][1]) < 0.001, state
    path = str(out / (label + ".png"))
    qa.snap(path)
    if label != "translated":
        hit = qa.eval(f"""
import numpy as np
from qa_vision import _load_pixels
w=drv.main_window()
a=max((a for a in w.screen.areas if a.type=='VIEW_3D'),key=lambda a:a.width*a.height)
r=next(r for r in a.regions if r.type=='WINDOW')
px=_load_pixels({path!r})
scale=px.shape[1]/w.width
x,y=round((r.x+r.width/2)*scale),round((r.y+r.height/2)*scale)
red,green,blue=px[y-3:y+4,x+10:x+125,:3].transpose(2,0,1)
result=int(((red>.48)&(red>green+.11)&(red>blue+.13)).any(axis=0).sum())
""")
        assert hit >= 10, (label, hit)


def pivot_cases():

    check_pivot(
        "translated",
        """
bpy.ops.mesh.primitive_cube_add(location=(10,0,0))
v.view_location=(10,0,0)
c.preferences.inputs.use_rotate_around_active=True
c.view_layer.update()
bpy.ops.view3d.view_orbit(type='ORBITRIGHT',angle=0.5)
    """,
    )
    check_pivot(
        "curves",
        """
for n,x in [(8,0.25),(2,-1)]:
    d=bpy.data.hair_curves.new('QA Curves')
    d.add_curves([n])
    for i,p in enumerate(d.points):
        p.position=(0,i/(n-1)*2-1,0)
    ob=bpy.data.objects.new('QA Curves '+str(n),d)
    ob.location.x=x
    c.collection.objects.link(ob)
    ob.select_set(True)
    c.view_layer.objects.active=ob
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.curves.select_all(action='SELECT')
assert len(c.objects_in_mode)==2
    """,
    )
    check_pivot(
        "drawings",
        """
d=bpy.data.grease_pencils.new('QA Drawings')
ob=bpy.data.objects.new('QA Drawings',d)
c.collection.objects.link(ob)
ob.select_set(True)
c.view_layer.objects.active=ob
for i in range(12):
    layer=d.layers.new('Layer '+str(i),set_active=True)
    drawing=layer.frames.new(1).drawing
    drawing.add_strokes([20])
    for j,p in enumerate(drawing.strokes[0].points):
        p.position=((i-5.5)/6,(j-9.5)/10,0)
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.grease_pencil.select_all(action='SELECT')
assert len(d.layers)==12
    """,
    )


failure = None
try:
    qa.step("Select a cube and activate Move in top orthographic view", setup)
    qa.step(
        "Drag Move across density, remesh, visibility and offset edit subdivision",
        exercise,
    )
    qa.step(
        "Check translated pivot, multiple Curves objects and Grease Pencil layers",
        pivot_cases,
    )
except Exception as exc:
    failure = repr(exc)
print(json.dumps(dict(ok=failure is None, steps=qa.log, failure=failure)))
sys.exit(int(failure is not None))
