# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport fixture, capture helpers and mutations for the retention replay."""
import struct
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
    if name.startswith('split'):
        # One picture per pane. The border between areas is blended by the window
        # manager and can change by one level between two full syncs.
        for i, area in enumerate(x for x in w.screen.areas if x.type=='VIEW_3D'):
            snap_area(name.replace('split', f'split{i}', 1), area)
        return
    if name.startswith('quad'):
        assert len(v.region_quadviews) == 4
    snap_area(name, a)

def snap_area(name, area):
    regions = [x for x in area.regions if x.type=='WINDOW']
    x = min(t.x for t in regions)
    y = min(t.y for t in regions)
    width = max(t.x+t.width for t in regions)-x
    height = max(t.y+t.height for t in regions)-y
    dx, dy = min(170,width//6), min(95,height//6)
    assert width-2*dx > 120 and height-2*dy > 120
    with override():
        assert w.mixar_qa_capture_frame(filepath=str(out/(name+'.png')),
            x=x+dx,y=y+dy,width=width-2*dx,height=height-2*dy)

def pair(name, require_hit=False):
    # The first frame after a view change differs from the next one even when both
    # are full syncs. Settle without invalidating: a stale list would stay stale.
    before = stats()
    draw()
    if require_hit:
        assert stats()[metric] > before[metric], (name, before, stats())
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
    ("hook", "mod=ob.modifiers.new('Hook','HOOK'); mod.object=empty", "ob.modifiers.remove(mod)"),
    ("fluid", "mod=ob.modifiers.new('Fluid','FLUID')", "ob.modifiers.remove(mod)"),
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


# Subdivision can be deferred to the GPU only for the last enabled modifier.
# Keep the input smooth, manifold and separate from the linked mesh fixture.
SUBDIV = """
sys_prefs.use_gpu_subdivision = True
cage = bpy.data.meshes.new('Cage')
cage.from_pydata([(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),
                  (-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)], [],
                 [(3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)],
                 shade_flat=False)
model = add('Wrapped', cage, (0,0,1))
target = add('Target', cage.copy(), (.35,0,1))
target.display_type = 'WIRE'
wrap = model.modifiers.new('Wrap','SHRINKWRAP')
wrap.target = target
wrap.offset = .05
sub = model.modifiers.new('Surface','SUBSURF')
sub.levels = 2
"""

CPU_READ = """
graph = ctx.evaluated_depsgraph_get()
evaluated = model.evaluated_get(graph)
mesh_copy = evaluated.to_mesh(depsgraph=graph)
try:
    assert len(mesh_copy.vertices) > len(cage.vertices)
finally:
    evaluated.to_mesh_clear()
"""

VERTEX = """
attr = ob.data.color_attributes.new(name='Tint', type='FLOAT_COLOR', domain='POINT')
ob.data.color_attributes.active_color = attr
for point in attr.data:
    point.color = (.1,.9,.2,1)
ob.data.update()
sh.color_type = 'VERTEX'
"""

# The first entry tests the setup. Later entries mutate the same warmed view.
# The last field requires a hit with or without a populated GPU subdivision cache.
REUSE_CASES = [
    ("solid=ob.modifiers.new('Shell','SOLIDIFY'); solid.thickness=.15",
     [("solidify", "", False),
      ("solidify-thickness", "solid.thickness=.45", False),
      ("solidify-hidden", "solid.show_viewport=False", False)],
     "ob.modifiers.remove(solid)"),
    ("con=child.constraints.new('COPY_LOCATION'); con.target=empty; "
     "con.influence=.4; con.show_expanded=True",
     [("constraint", "", False),
      ("constraint-target", "empty.location.z+=1.5", False),
      ("constraint-collapse", "ev=child.evaluated_get(ctx.evaluated_depsgraph_get()); "
       "ev.constraints[0].show_expanded=False", False)],
     "child.constraints.remove(con); empty.location.z=0"),
    (SUBDIV,
     [("gpu-subdivision", "", True),
      ("cpu-read", CPU_READ, True),
      ("subdivision-level", "sub.levels=3", True),
      ("shrinkwrap-target", "target.location.x+=.4", True),
      ("subdivision-limit", "sub.use_limit_surface=False", True),
      ("subdivision-adaptive", "sub.use_adaptive_subdivision=True", True),
      ("subdivision-disabled", "sub.show_viewport=False", False),
      ("subdivision-enabled", "sub.show_viewport=True", True),
      ("gpu-off", "sys_prefs.use_gpu_subdivision=False", False),
      ("gpu-on", "sys_prefs.use_gpu_subdivision=True", True),
      ("subdivision-before-wrap", "model.modifiers.move(1,0)", False)],
     "bpy.data.objects.remove(model,do_unlink=True); bpy.data.objects.remove(target,do_unlink=True)"),
    ("sh.light='MATCAP'; original=sh.studio_light",
     [("matcap-light", "", False),
      ("matcap-replace", "sh.studio_light=next(light.name for light in prefs.studio_lights "
       "if light.type=='MATCAP' and light.name!=original)", False),
      ("matcap-flip", "assert ops.view3d.toggle_matcap_flip()=={'FINISHED'}", False)],
     "ops.view3d.toggle_matcap_flip(); sh.studio_light=original; sh.light='STUDIO'"),
    ("sh.color_type='RANDOM'",
     [("random-color", "", False), ("random-rename", "child.name='Renamed'", False)],
     "child.name='RetainChild'; sh.color_type='MATERIAL'"),
    (VERTEX,
     [("vertex-color", "", False),
      ("vertex-edit", "attr.data[4].color=(1,0,0,1); ob.data.update()", False)],
     "sh.color_type='MATERIAL'; ob.data.color_attributes.remove(attr)"),
    ("sh.show_cavity=True; sh.cavity_type='BOTH'; ridge=sh.cavity_ridge_factor",
     [("cavity-both", "", False),
      ("cavity-factor", "sh.cavity_ridge_factor=.25 if ridge!=.25 else .75", False)],
     "sh.cavity_ridge_factor=ridge; sh.show_cavity=False"),
]
