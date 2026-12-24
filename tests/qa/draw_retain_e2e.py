# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Use a disposable, idle QA window. Replaces its document and tests file reload.

QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT follow render_redraw_e2e.py.
Run once normally and again with MIXAR_DRAW_RETAIN=verify on the app process.
The app saves the composited viewport, including both Workbench and overlays.
"""
import json
import os
from pathlib import Path
import struct
import sys
import time
import zlib


def png_rows(path):
    """Same encoder and options for both captures. Ignore ancillary PNG metadata."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", path
    offset, chunks = 8, []
    while offset < len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        payload = data[offset + 8:offset + 8 + size]
        crc, = struct.unpack_from(">I", data, offset + 8 + size)
        assert zlib.crc32(kind + payload) == crc, path
        if kind == b"IHDR":
            header = payload
        if kind == b"IDAT":
            chunks.append(payload)
        offset += size + 12
    width, height, bits, color, _, _, interlace = struct.unpack(">IIBBBBB", header)
    assert bits == 8 and color in (2, 6) and not interlace, path
    rows = zlib.decompress(b"".join(chunks))
    assert len(rows) == height * (1 + width * (3 if color == 2 else 4)), path
    return header, rows


PRELUDE = """
import json, os, gpu
from mathutils import Quaternion, Vector
from pathlib import Path
ctx = bpy.context
wm = ctx.window_manager
w = drv.main_window()
ops = bpy.ops
prefs = ctx.preferences
sys_prefs = prefs.system
theme = prefs.themes[0].view_3d
metric = 'verified' if os.getenv('MIXAR_DRAW_RETAIN') == 'verify' else 'reused'

def stats():
    return json.loads(wm.mixar_draw_retain_stats)

def bind():
    global a, r, v, rv, sh, ov, s, vl
    a = max((x for x in w.screen.areas if x.type=='VIEW_3D'), key=lambda x:x.width*x.height)
    r = [x for x in a.regions if x.type=='WINDOW'][-1]
    v = a.spaces.active
    rv = r.data
    sh, ov, s, vl = v.shading, v.overlay, w.scene, w.view_layer

def override():
    return ctx.temp_override(window=w, screen=w.screen, area=a, region=r)

def draw():
    bind()
    with override():
        a.tag_redraw()
        assert ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1) == {'FINISHED'}
    bind()

def orbit(minimum=1):
    before = stats()
    for i in range(5):
        rv.view_rotation = Quaternion((0,0,1), 0.021) @ rv.view_rotation
        draw()
        now = stats()
        assert not now['mismatches'], now
        if now[metric] - before[metric] >= minimum:
            return
        before = now
    raise AssertionError(('orbit never hit', before, now))

def snap(name):
    # Exclude window chrome, the open drawer and the status toast at the edges.
    areas = [x for x in w.screen.areas if x.type=='VIEW_3D'] if name.startswith('split') else [a]
    if name.startswith('quad'):
        assert len(v.region_quadviews) == 4
    regions = [x for area in areas for x in area.regions if x.type=='WINDOW']
    x = min(t.x for t in regions)
    y = min(t.y for t in regions)
    width = max(t.x+t.width for t in regions)-x
    height = max(t.y+t.height for t in regions)-y
    dx, dy = min(170,width//6), min(95,height//6)
    assert width-2*dx > 120 and height-2*dy > 120
    with override():
        assert w.mixar_qa_capture_frame(filepath=str(out/(name+'.png')),
            x=x+dx,y=y+dy,width=width-2*dx,height=height-2*dy)

def pair(name):
    # The first frame after a view change differs from the next one even when both
    # are full syncs. Settle without invalidating: a stale list would stay stale.
    draw()
    snap(name+'-actual')
    before = stats()
    wm.mixar_draw_retain_invalidate()
    draw()
    now = stats()
    assert now['full'] > before['full'] and now[metric] == before[metric], (name,before,now)
    assert now['mismatches'] == 0, (name,now)
    snap(name+'-full')

def add(name, data, location, group=None):
    ob = bpy.data.objects.new(name,data)
    (group or s.collection).objects.link(ob)
    ob.location = location
    return ob

def subjects():
    global ob, child, cam, lamp, empty, group, mat, image
    ob, child, cam, lamp, empty = [s.objects['Retain'+n] for n in ('Mesh','Child','Cam','Lamp','Empty')]
    group = child.users_collection[0]
    mat = ob.data.materials[0]
    image = bpy.data.images['RetainImage']

def stroke():
    import blf
    blf.position(0, r.width//2, r.height//2, 0)
    blf.size(0, 24)
    blf.color(0, 1, .2, 0, 1)
    blf.draw(0, 'Viewport stroke')

def offscreen():
    fb = gpu.types.GPUOffScreen(240,180)
    try:
        fb.draw_view3d(s,vl,v,r,rv.view_matrix,rv.window_matrix)
    finally:
        fb.free()

bind()
"""

SETUP = """
assert bpy.app.use_event_simulate and s.name == 'RetainMain'
assert len([x for x in w.screen.areas if x.type=='VIEW_3D']) == 1
sys_prefs.viewport_aa = 'OFF'
sys_prefs.vbo_time_out = 1
sys_prefs.vbo_collection_rate = 1
prefs.view.smooth_view = 0
v.show_gizmo = v.show_object_viewport_mesh = v.show_object_viewport_light = True
v.use_render_border = v.use_local_collections = False
v.clip_end = 1000
sh.type = 'SOLID'
sh.show_cavity = sh.show_backface_culling = sh.use_world_space_lighting = False
ov.show_wireframes = ov.show_object_origins_all = False
sh.light = 'STUDIO'
sh.color_type = 'MATERIAL'
sh.show_shadows = sh.use_dof = sh.show_xray = False
ov.show_overlays = ov.show_extras = ov.show_floor = True
ov.show_stats = ov.show_text = False
ov.show_outline_selected = ov.show_object_origins = True
ov.show_relationship_lines = True
rv.view_perspective = 'PERSP'
rv.view_location = (0,0,0)
rv.view_distance = 12
rv.view_rotation = Quaternion((1,0,0),1.1)
s.render.use_border = False
s.render.engine = 'BLENDER_WORKBENCH'
group = bpy.data.collections.new('RetainGroup')
s.collection.children.link(group)
mesh = bpy.data.meshes.new('RetainMesh')
mesh.from_pydata([(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0),(0,0,1.8),
                   (0,0,2.1),(.4,.1,2.5)],[(5,6)],[(3,2,1,0),(0,1,4),(1,2,4),(2,3,4),(3,0,4)])
mesh.update()
mesh.uv_layers.new()
mat = bpy.data.materials.new('RetainMat')
mat.diffuse_color = (.9,.25,.05,1)
mesh.materials.append(mat)
ob = add('RetainMesh',mesh,(0,0,0))
child = add('RetainChild',mesh.copy(),(2,0,.2),group)
child.parent = ob
child.scale = (-.6,.6,.6)
empty = add('RetainEmpty',None,(-2,0,0))
lamp = add('RetainLamp',bpy.data.lights.new('RetainLight','POINT'),(1,0,2.5))
cam = add('RetainCam',bpy.data.cameras.new('RetainCamera'),(-3,1,2))
cam.rotation_euler = (Vector((0,0,0))-cam.location).to_track_quat('-Z','Y').to_euler()
s.camera = v.camera = cam
image = bpy.data.images.new('RetainImage',width=32,height=32)
image.generated_color = (.1,.7,.2,1)
tex = mat.node_tree.nodes.new('ShaderNodeTexImage')
tex.image = image
mat.node_tree.nodes.active = tex
bg = cam.data.background_images.new()
bg.image = image
cam.data.show_background_images = True
for i in range(42):
    item = add('RetainLinked',mesh,((i%7-3)*.9,(i//7-3)*.9,-.7))
    item.scale = (.2,.2,.2)
s.view_layers.new('RetainLayer')
other = bpy.data.scenes.new('RetainOther')
other.collection.objects.link(child)
vl.update()
vl.objects.active = ob
ob.select_set(True)
vl.update()
draw()
orbit()
pair('orbit')
result = [sys_prefs.gpu_backend,metric,stats()]
"""

# Each statement runs inside the target region. Reacquire RNA after every operator
# that could replace a screen, region, scene, graph or undo database.
CASES = [
    ("pan", "rv.view_location.x += .25", "rv.view_location.x -= .25"),
    ("zoom", "rv.view_distance = 9", "rv.view_distance = 12"),
    ("projection", "rv.view_perspective='ORTHO'", "rv.view_perspective='PERSP'"),
    ("selection", "child.select_set(True)", "child.select_set(False)"),
    ("active", "vl.objects.active=child", "vl.objects.active=ob"),
    ("hide", "child.hide_set(True)", "child.hide_set(False)"),
    ("visibility", "child.hide_viewport=True", "child.hide_viewport=False"),
    ("collection-hide", "group.hide_viewport=True", "group.hide_viewport=False"),
    ("exclude", "vl.layer_collection.children[group.name].exclude=True",
     "vl.layer_collection.children[group.name].exclude=False"),
    ("local-collections", "v.use_local_collections=True", "v.use_local_collections=False"),
    ("local-view", "assert ops.view3d.localview(frame_selected=False)=={'FINISHED'}",
     "assert ops.view3d.localview(frame_selected=False)=={'FINISHED'}"),
    ("filter", "v.show_object_viewport_mesh=False", "v.show_object_viewport_mesh=True"),
    ("light-color", "lamp.data.color=(1,.1,.2); lamp.data.shadow_soft_size=.5",
     "lamp.data.color=(1,1,1); lamp.data.shadow_soft_size=0"),
    ("camera-icon", "cam.data.lens=24; cam.data.show_limits=True",
     "cam.data.lens=50; cam.data.show_limits=False"),
    ("empty-icon", "empty.empty_display_type='CUBE'", "empty.empty_display_type='PLAIN_AXES'"),
    ("lights", "v.show_object_viewport_light=False", "v.show_object_viewport_light=True"),
    ("transform", "ob.location.x=.75", "ob.location.x=0"),
    ("evaluated", "ev=ob.evaluated_get(ctx.evaluated_depsgraph_get()); ev.display_type='WIRE'",
     "ob.update_tag()"),
    ("geometry", "ob.data.vertices[4].co.z=3; ob.data.update()",
     "ob.data.vertices[4].co.z=1.8; ob.data.update()"),
    ("dirty", "ob.evaluated_get(ctx.evaluated_depsgraph_get()).data.update_gpu_tag()", ""),
    ("relations", "new=add('RetainNew',ob.data,(-2,0,1))", "bpy.data.objects.remove(new,do_unlink=True)"),
    ("parent", "child.parent=None", "child.parent=ob"),
    ("instance", "empty.instance_collection=group; empty.instance_type='COLLECTION'",
     "empty.instance_type='NONE'; empty.instance_collection=None"),
    ("modifier", "mod=ob.modifiers.new('Test','MIRROR')", "ob.modifiers.remove(mod)"),
    ("curve", "curve=add('Curve',bpy.data.curves.new('Curve','CURVE'),(0,1,0))",
     "bpy.data.objects.remove(curve,do_unlink=True)"),
    ("material", "mat.diffuse_color=(.02,.4,1,.55)", "mat.diffuse_color=(.9,.25,.05,1)"),
    ("object-color", "sh.color_type='OBJECT'; ob.color=(.2,1,.4,1)", "sh.color_type='MATERIAL'"),
    ("texture", "sh.color_type='TEXTURE'; image.pixels[:]=[.9,.1,.2,1]*1024; image.update()",
     "sh.color_type='MATERIAL'"),
    ("image-empty", "empty.empty_display_type='IMAGE'; empty.data=image",
     "empty.data=None; empty.empty_display_type='PLAIN_AXES'"),
    ("random", "sh.color_type='RANDOM'", "sh.color_type='MATERIAL'"),
    ("single", "sh.color_type='SINGLE'; sh.single_color=(.1,.2,.8)", "sh.color_type='MATERIAL'"),
    ("matcap", "sh.light='MATCAP'", "sh.light='STUDIO'"),
    ("wire", "ov.show_wireframes=True; ov.wireframe_threshold=.22", "ov.show_wireframes=False"),
    ("xray", "sh.show_xray=True; sh.xray_alpha=.28", "sh.show_xray=False"),
    ("cavity", "sh.show_cavity=True; sh.cavity_type='BOTH'", "sh.show_cavity=False"),
    ("shadows", "sh.show_shadows=True", "sh.show_shadows=False"),
    ("backface", "sh.show_backface_culling=True", "sh.show_backface_culling=False"),
    ("outline", "ov.show_outline_selected=False", "ov.show_outline_selected=True"),
    ("origins", "ov.show_object_origins_all=True", "ov.show_object_origins_all=False"),
    ("extras", "ov.show_extras=False", "ov.show_extras=True"),
    ("lines", "ov.show_relationship_lines=False", "ov.show_relationship_lines=True"),
    ("in-front", "ob.show_in_front=True", "ob.show_in_front=False"),
    ("text", "ov.show_text=True; ob.show_name=True", "ob.show_name=False; ov.show_text=False"),
    ("grid", "ov.show_floor=False", "ov.show_floor=True"),
    ("cursor", "s.cursor.location=(2,1,0)", "s.cursor.location=(0,0,0)"),
    ("overlay", "ov.show_overlays=False", "ov.show_overlays=True"),
    ("gizmo", "v.show_gizmo=False", "v.show_gizmo=True"),
    ("theme", "old=tuple(theme.object_active); theme.object_active=(0,1,0)", "theme.object_active=old"),
    ("display", "s.display.light_direction=(1,0,0)", "s.display.light_direction=(0,0,1)"),
    ("border", "v.use_render_border=True", "v.use_render_border=False"),
    ("clip", "assert ops.view3d.clip_border(xmin=20,xmax=r.width//2,ymin=20,ymax=r.height-20)=={'FINISHED'}",
     "assert ops.view3d.clip_border('INVOKE_DEFAULT')=={'FINISHED'}"),
    ("scene-border", "s.render.use_border=True", "s.render.use_border=False"),
    ("clip-range", "v.clip_end=12", "v.clip_end=1000"),
    ("camera", "cam.data.passepartout_alpha=.93; cam.data.show_passepartout=True; rv.view_perspective='CAMERA'",
     "rv.view_perspective='PERSP'"),
    ("dof", "cam.data.dof.use_dof=True; sh.use_dof=True; rv.view_perspective='CAMERA'",
     "rv.view_perspective='PERSP'; sh.use_dof=False; cam.data.dof.use_dof=False"),
    ("edit", "assert ops.object.mode_set(mode='EDIT')=={'FINISHED'}", "ops.object.mode_set(mode='OBJECT')"),
    ("paint", "assert ops.object.mode_set(mode='TEXTURE_PAINT')=={'FINISHED'}; "
     "image.pixels[:]=[.2,.7,.3,1]*1024; image.update()",
     "ops.object.mode_set(mode='OBJECT')"),
    ("frame", "ob.keyframe_insert('location',frame=1); ob.location.y=2; "
     "ob.keyframe_insert('location',frame=5); s.frame_set(5)", "s.frame_set(1); ob.animation_data_clear()"),
    ("engine", "sh.type='WIREFRAME'", "sh.type='SOLID'"),
    ("studio", "sh.use_world_space_lighting=True; sh.studiolight_rotate_z=1.2",
     "sh.use_world_space_lighting=False"),
    ("render-engine", "s.render.engine='CYCLES'", "s.render.engine='BLENDER_WORKBENCH'"),
    ("layer", "base=vl.name; w.view_layer=s.view_layers['RetainLayer']", "w.view_layer=s.view_layers[base]"),
    ("scene", "base=s.name; w.scene=bpy.data.scenes['RetainOther']", "w.scene=bpy.data.scenes[base]"),
    ("depth", "assert 'FINISHED' in ops.view3d.cursor3d('INVOKE_DEFAULT',use_depth=True)",
     "s.cursor.location=(0,0,0)"),
    ("offscreen", "offscreen()", ""),
    ("pick", "ops.view3d.select(location=(r.width//2,r.height//2),deselect_all=True)",
     "ob.select_set(True); vl.objects.active=ob"),
    ("scale", "old=prefs.view.ui_scale; prefs.view.ui_scale=old*1.1", "prefs.view.ui_scale=old"),
]

CASE = """
subjects()
orbit()
with override():
    exec(change,globals())
bind()
vl.update()
before = stats()
draw()
if name not in ('pan','zoom','pick','offscreen','scale','cursor','depth'):
    assert stats()['full'] > before['full'], (name, before, stats())
pair(name)
if name in ('wire','cavity','material','in-front','selection','projection','overlay','theme'):
    orbit()
    pair(name+'-orbit')
with override():
    exec(reset,globals())
bind()
vl.update()
orbit()
result = stats()
"""


MOVING = """
start = rv.view_rotation.copy()
for step in range(3):
    base = Quaternion((0,0,1), .37*step) @ start
    for arm in ('full', 'again', 'retained'):
        for angle in (.3, .1, 0):
            rv.view_rotation = Quaternion((0,0,1), angle) @ base
            if angle == 0 and arm != 'retained':
                wm.mixar_draw_retain_invalidate()
            before = stats()
            draw()
        assert (stats()[metric] > before[metric]) == (arm == 'retained'), (step, arm, before, stats())
        assert not stats()['mismatches'], stats()
        snap(f'moving-{sys_prefs.viewport_aa}-{step}-{arm}')
rv.view_rotation = start
"""


def run(qa):
    from lib import ensure_scenes_drawer
    out = Path(os.environ["QA_SCENARIO_OUT"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    prefix = PRELUDE + f"\nout=Path({str(out)!r})\n"

    def execute(code):
        return qa.cmd("eval", code=prefix + code, _sock_timeout=90)

    def compare(name):
        pair = [png_rows(out / f"{name}-{part}.png") for part in ("actual", "full")]
        assert pair[0] == pair[1], f"{name}: different pixels, see {out}"
        return pair[0]

    ensure_scenes_drawer(qa)
    previous = execute("""
result = [sys_prefs.viewport_aa,sys_prefs.vbo_time_out,sys_prefs.vbo_collection_rate,
          prefs.view.smooth_view,prefs.view.ui_scale,list(theme.object_active)]
""")
    # Leave the existing scene intact. A new scene also excludes startup objects
    # with unsupported modifiers or image empties.
    execute("w.scene=bpy.data.scenes.new('RetainMain')")
    start = time.monotonic()
    try:
        print("fixture", execute(SETUP), flush=True)
        reference = compare("orbit")
        # Match sample indices by restarting accumulation at exactly the same
        # two views. Consecutive accumulation frames cannot be compared.
        execute("""
sys_prefs.viewport_aa = '5'
# The first pass after changing the sample count differs, however it is synced.
for arm in ('full', 'actual', 'full'):
    rv.view_distance = 10
    draw()
    rv.view_distance = 12
    draw()
    before = stats()
    if arm == 'full':
        wm.mixar_draw_retain_invalidate()
    draw()
    assert (stats()[metric] > before[metric]) == (arm == 'actual'), stats()
    assert stats()['full' if arm == 'full' else metric] > before['full' if arm == 'full' else metric]
    snap('jitter-'+arm)
sys_prefs.viewport_aa = 'OFF'
orbit()
w.event_simulate(type='MOUSEMOVE',value='NOTHING',x=r.x+r.width//2,y=r.y+r.height//2)
""")
        compare("jitter")
        execute("""
draw()
pair('hover')
orbit()
handler = bpy.types.SpaceView3D.draw_handler_add(stroke, (), 'WINDOW', 'POST_PIXEL')
try:
    draw()
    pair('callback')
finally:
    bpy.types.SpaceView3D.draw_handler_remove(handler, 'WINDOW')
orbit()
from mixar.modules.scribble_mark.core import overlay as ink
assert not wm.mixar_mark_armed
x, y = r.width//2, r.height//2
ink.install()
try:
    ink.set_target(a.as_pointer(),r.as_pointer())
    ink.set_live_strokes([[(x-55,y),(x,y+40),(x+55,y)]])
    wm.mixar_mark_armed = True
    draw()
    pair('scribble')
finally:
    wm.mixar_mark_armed = False
    ink.reset()
    ink.remove()
orbit()
""")
        # Moving frames: reach one view along one path, changing only how the last
        # frame is built. Two full arms prove that the comparison is repeatable.
        for aa in ("OFF", "8"):
            execute(f"sys_prefs.viewport_aa={aa!r}\n" + MOVING)
            for step in range(3):
                shots = [png_rows(out / f"moving-{aa}-{step}-{arm}.png")
                         for arm in ("full", "again", "retained")]
                assert shots[0] == shots[1], f"moving {aa} {step}: full syncs differ"
                assert shots[0] == shots[2], f"moving {aa} {step}: retained frame differs"
        execute("sys_prefs.viewport_aa='OFF'\ndraw()\norbit()")
        compare("hover")
        compare("callback")
        compare("scribble")
        for name, change, reset in CASES:
            counts = execute(f"name,change,reset={((name, change, reset))!r}\n" + CASE)
            pixels = compare(name)
            if name in ("wire","cavity","material","in-front","selection","projection","overlay","theme"):
                compare(name+"-orbit")
            if name == "filter":
                assert pixels != reference, "no visible geometry change"
            print("PASS", name, counts["reused"], counts["verified"], flush=True)
        # The event loop lays out the new regions, so toggle in a call of its own.
        toggle = "with override():\n    assert ops.screen.region_quadview()=={'FINISHED'}"
        execute("orbit()\n" + toggle)
        execute("draw()\npair('quad')\norbit(4)\npair('quad-orbit')\n" + toggle)
        compare("quad")
        compare("quad-orbit")
        execute("draw()\npair('closed')\norbit()")
        compare("closed")
        execute("""
subjects()
with override():
    assert ops.ed.undo_push(message='Retention baseline')=={'FINISHED'}
    ob.location.x=1.5
    assert ops.ed.undo_push(message='Retention move')=={'FINISHED'}
""")
        for action, x in (("undo", 0), ("redo", 1.5)):
            execute(f"""
orbit()
with override():
    assert ops.ed.{action}()=={{'FINISHED'}}
bind()
vl.update()
assert abs(s.objects['RetainMesh'].location.x-{x}) < .001
draw()
pair('{action}')
orbit()
""")
            compare(action)
        execute("""
path=str(out/'reload.blend')
with override():
    assert ops.wm.save_as_mainfile(filepath=path,copy=True,check_existing=False)=={'FINISHED'}
orbit()
""")
        execute("ops.wm.open_mainfile(filepath=str(out/'reload.blend'),load_ui=False)")
        ensure_scenes_drawer(qa)
        execute("draw()\npair('load')\norbit()")
        compare("load")
        # Leave the split until the disposable app closes. Unlike quad view,
        # these two areas have independent View3D settings on the same graph.
        execute("""
with override():
    assert ops.screen.area_split(direction='VERTICAL',factor=.6)=={'FINISHED'}
draw()
""")
        counts = execute("""
other, = [x for x in w.screen.areas if x.type=='VIEW_3D' and x != a]
side = other.spaces.active
side.region_3d.view_rotation = Quaternion((1,0,0),.4)
side.shading.color_type = 'SINGLE'
side.shading.single_color = (.1,.85,.3)
side.overlay.show_overlays = False
draw()
orbit(2)
pair('split')
before = stats()
side.show_object_viewport_mesh = False
draw()
assert stats()['full'] > before['full']
pair('split-filter')
orbit(2)
result=stats()
""")
        compare("split")
        compare("split-filter")
        assert counts["mismatches"] == 0
        return {"seconds": round(time.monotonic()-start, 2), "stats": counts}
    finally:
        execute(f"""
(sys_prefs.viewport_aa,sys_prefs.vbo_time_out,sys_prefs.vbo_collection_rate,
 prefs.view.smooth_view,prefs.view.ui_scale,theme.object_active)={previous!r}
""")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
    from lib import QA
    print(json.dumps(run(QA()), indent=2))
