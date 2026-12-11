# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent-style scripts of ``stale_id_wrapper_e2e.py`` (mixar-backend#2205).

Each case keeps wrappers of a data-block, frees the data-block and probes the
kept wrappers; ``CASES`` pairs it with the verdict expected on a fixed build.
Every script sets ``__RESULT__`` and runs both in the agent sandbox and
headless.
"""

REF = 'ReferenceError'

# Shared helpers, prepended to every case; written for the agent sandbox (no
# dunder access, only its modules). `_probe` runs one access of a kept wrapper
# and names what it raised; `_churn` reuses the freed blocks.
PRELUDE = '''
import bpy, random
from mathutils import Vector

def _key(case):
    return 'QA2205_%s_%08d' % (case, random.randrange(10 ** 8))

def _probe(fn):
    try:
        fn()
    except ReferenceError:
        return 'ReferenceError'
    except Exception as exc:
        return repr(exc).split('(')[0]
    return 'no error'

def _churn():
    junk = [bpy.data.meshes.new('QA2205_junk') for _ in range(300)]
    for me in junk:
        bpy.data.meshes.remove(me)

def _mesh(key):
    me = bpy.data.meshes.new(key)
    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    return me

def _object(key, location=(0, 0, 0)):
    ob = bpy.data.objects.new(key, _mesh(key))
    bpy.context.scene.collection.objects.link(ob)
    ob.location = location
    bpy.context.view_layer.update()
    return ob

def _cleanup():
    for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images,
                 bpy.data.collections, bpy.data.node_groups, bpy.data.scenes):
        for item in [i for i in coll if i.name.startswith('QA2205_')]:
            coll.remove(item)
    return len([o for o in bpy.data.objects if o.name.startswith('QA2205_')])
'''

# The crash report's shape: a kept `matrix_world` view compared after the
# object was removed through another reference.
OBJECT_REMOVE = '''
key = _key('object')
_object(key, (1, 2, 3))
kept = [[bpy.data.objects[key].matrix_world.translation]]
location = bpy.data.objects[key].location
modifiers = bpy.data.objects[key].modifiers
before = tuple(round(v, 3) for v in kept[0][0])
bpy.data.objects.remove(bpy.data.objects[key])
_churn()
def _write():
    location.x = 5.0
__RESULT__ = {
    'before': before == (1.0, 2.0, 3.0),
    'compare': _probe(lambda: kept == [[Vector((1, 2, 3))]]),
    'read': _probe(lambda: tuple(kept[0][0])),
    'write': _probe(_write),
    'collection': _probe(lambda: len(modifiers)),
    'call': _probe(lambda: modifiers.new('QA2205', 'SUBSURF')),
    'leftover': _cleanup(),
}
'''

# Deleted the way agent scripts usually do it: the operator, then a batch.
OBJECT_DELETE_OPS = '''
key = _key('opsdelete')
ob = _object(key, (4, 5, 6))
other = _object(key + 'b')
kept = ob.matrix_world.translation
scale = other.scale
select_set = ob.select_set
with bpy.context.temp_override(selected_objects=[ob]):
    bpy.ops.object.delete()
bpy.data.batch_remove([other])
_churn()
def _write():
    scale[0] = 2.0
__RESULT__ = {
    'deleted': bpy.data.objects.get(key) is None and bpy.data.objects.get(key + 'b') is None,
    'read': _probe(lambda: tuple(kept)),
    'write': _probe(_write),
    'kept_function': _probe(lambda: select_set(True)),
    'leftover': _cleanup(),
}
'''

MESH = '''
key = _key('mesh')
me = _mesh(key)
vertices = me.vertices
vertex = me.vertices[0]
co = me.vertices[1].co
polygons = me.polygons
bpy.data.meshes.remove(bpy.data.meshes[key])
_churn()
def _write():
    vertex.select = True
def _write_co():
    co.x = 2.0
__RESULT__ = {
    'collection': _probe(lambda: len(vertices)),
    'item': _probe(lambda: tuple(vertex.co)),
    'vector': _probe(lambda: co.x),
    'write': _probe(_write),
    'write_vector': _probe(_write_co),
    'index': _probe(lambda: polygons[0]),
    'foreach': _probe(lambda: vertices.foreach_get('co', [0.0] * 9)),
    'leftover': _cleanup(),
}
'''

MATERIAL = '''
key = _key('material')
mat = bpy.data.materials.new(key)
try:
    mat.use_nodes = True
except Exception:
    pass
color = mat.diffuse_color
nodes = mat.node_tree.nodes
links = mat.node_tree.links
bpy.data.materials.remove(bpy.data.materials[key])
_churn()
def _write():
    color[0] = 0.25
__RESULT__ = {
    'array_read': _probe(lambda: color[1]),
    'array_write': _probe(_write),
    'array_list': _probe(lambda: list(color)),
    'tree_nodes': _probe(lambda: len(nodes)),
    'tree_call': _probe(lambda: nodes.new('ShaderNodeRGB')),
    'tree_links': _probe(lambda: links.keys()),
    'leftover': _cleanup(),
}
'''

IMAGE = '''
key = _key('image')
img = bpy.data.images.new(key, 8, 8)
size = img.size
pixels = img.pixels
colorspace = img.colorspace_settings
bpy.data.images.remove(bpy.data.images[key])
_churn()
def _write():
    pixels[0] = 1.0
__RESULT__ = {
    'array_read': _probe(lambda: size[0]),
    'pixels_len': _probe(lambda: len(pixels)),
    'pixels_write': _probe(_write),
    'struct': _probe(lambda: colorspace.name),
    'leftover': _cleanup(),
}
'''

COLLECTION = '''
key = _key('collection')
coll = bpy.data.collections.new(key)
bpy.context.scene.collection.children.link(coll)
ob = _object(key)
objects = coll.objects
children = coll.children
link = coll.objects.link
bpy.data.collections.remove(bpy.data.collections[key])
_churn()
__RESULT__ = {
    'collection': _probe(lambda: len(objects)),
    'contains': _probe(lambda: key in children),
    'call': _probe(lambda: objects.link(ob)),
    'kept_function': _probe(lambda: link(ob)),
    'object_alive': ob.name == key,
    'leftover': _cleanup(),
}
'''

NODE_TREE = '''
key = _key('nodetree')
tree = bpy.data.node_groups.new(key, 'GeometryNodeTree')
frame = tree.nodes.new('NodeFrame')
nodes = tree.nodes
links = tree.links
interface = tree.interface
bpy.data.node_groups.remove(bpy.data.node_groups[key])
_churn()
__RESULT__ = {
    'nodes': _probe(lambda: len(nodes)),
    'call': _probe(lambda: nodes.new('NodeFrame')),
    'links': _probe(lambda: len(links)),
    'interface': _probe(lambda: len(interface.items_tree)),
    'node': _probe(lambda: frame.name),
    'leftover': _cleanup(),
}
'''

SCENE = '''
key = _key('scene')
scene = bpy.data.scenes.new(key)
render = scene.render
tool_settings = scene.tool_settings
root_objects = scene.collection.objects
cursor = scene.cursor.location
bpy.data.scenes.remove(bpy.data.scenes[key])
_churn()
def _write():
    render.resolution_x = 64
__RESULT__ = {
    'struct_read': _probe(lambda: render.resolution_x),
    'struct_write': _probe(_write),
    'settings': _probe(lambda: tool_settings.use_snap),
    'embedded_collection': _probe(lambda: len(root_objects)),
    'vector': _probe(lambda: tuple(cursor)),
    'leftover': _cleanup(),
}
'''

# The depsgraph's evaluated copy of an object goes when the object does.
EVALUATED = '''
key = _key('evaluated')
ob = _object(key, (7, 8, 9))
depsgraph = bpy.context.evaluated_depsgraph_get()
ob_eval = ob.evaluated_get(depsgraph)
kept = ob_eval.matrix_world.translation
before = tuple(round(v, 3) for v in kept)
modifiers = ob_eval.modifiers
bpy.data.objects.remove(ob)
bpy.context.view_layer.update()
_churn()
__RESULT__ = {
    'before': before == (7.0, 8.0, 9.0),
    'read': _probe(lambda: tuple(kept)),
    'collection': _probe(lambda: len(modifiers)),
    'leftover': _cleanup(),
}
'''

# `inst.object` of an instance is the iterator's temporary object: gone with
# the loop (the gap the MIXAR-2146 thick wrap left open).
INSTANCE_OBJECT = '''
key = _key('instance')
host = _object(key)
child = _object(key + 'child')
child.parent = host
host.instance_type = 'VERTS'
bpy.context.view_layer.update()
depsgraph = bpy.context.evaluated_depsgraph_get()
objects = []
matrices = []
for inst in depsgraph.object_instances:
    if inst.is_instance:
        objects.append(inst.object)
        matrices.append(inst.object.matrix_world)
_churn()
__RESULT__ = {
    'instances': len(matrices),
    'matrix': sorted(set(_probe(lambda m=m: tuple(m.translation)) for m in matrices)),
    'object': sorted(set(_probe(lambda o=o: o.name) for o in objects)),
    'leftover': _cleanup(),
}
'''

# Live wrappers are untouched: removing another data-block, a depsgraph
# update and the instance loop itself must not invalidate anything.
VALID = '''
key = _key('valid')
ob = _object(key, (1, 2, 3))
other = _object(key + 'other')
translation = ob.matrix_world.translation
location = ob.location
vertices = ob.data.vertices
vertex = ob.data.vertices[0]
render = bpy.context.scene.render
link = bpy.context.scene.collection.objects.link
bpy.data.objects.remove(other)
bpy.data.meshes.remove(bpy.data.meshes[key + 'other'])
_churn()
location.x = 4.0
bpy.context.view_layer.update()
depsgraph = bpy.context.evaluated_depsgraph_get()
inside_loop = [tuple(round(v, 3) for v in inst.object.matrix_world.translation)
               for inst in depsgraph.object_instances if inst.object.name == key]
extra = _object(key + 'extra')
bpy.context.scene.collection.objects.unlink(extra)
link(extra)
__RESULT__ = {
    'view_follows': tuple(round(v, 3) for v in translation) == (4.0, 2.0, 3.0),
    'vertices': len(vertices) == 3 and tuple(vertex.co) == (0.0, 0.0, 0.0),
    'scene_struct': render.resolution_x > 0,
    'inside_loop': inside_loop == [(4.0, 2.0, 3.0)],
    'kept_function': extra.name in bpy.context.scene.collection.objects,
    'same_wrapper': bpy.data.objects[key] == ob,
    'leftover': _cleanup(),
}
'''

# A file reload frees every data-block of the old file.
RELOAD = '''
key = _key('reload')
ob = _object(key, (1, 2, 3))
kept = [[ob.matrix_world.translation]]
vertices = ob.data.vertices
render = bpy.context.scene.render
bpy.ops.wm.read_homefile()
_churn()
__RESULT__ = {
    'compare': _probe(lambda: kept == [[Vector((1, 2, 3))]]),
    'collection': _probe(lambda: len(vertices)),
    'struct': _probe(lambda: render.resolution_x),
    'object': _probe(lambda: ob.name),
    'new_file': bpy.data.objects.get(key) is None,
    'leftover': _cleanup(),
}
'''

# Undo back to before the object existed: memfile undo frees it.
UNDO = '''
key = _key('undo')
bpy.ops.ed.undo_push(message='QA2205 before')
ob = _object(key, (1, 2, 3))
bpy.ops.ed.undo_push(message='QA2205 object')
kept = ob.matrix_world.translation
vertices = ob.data.vertices
bpy.ops.ed.undo()
_churn()
__RESULT__ = {
    'undone': bpy.data.objects.get(key) is None,
    'read': _probe(lambda: tuple(kept)),
    'collection': _probe(lambda: len(vertices)),
    'leftover': _cleanup(),
}
'''

def _ref(probes, **exact):
    """Expected verdict: every named probe raised ReferenceError, plus exact values."""
    return {**{probe: REF for probe in probes.split()}, **exact}


CASES = (
    # Valid use first, so its verdict is recorded even when a later case kills
    # the unfixed app; the report's shape next; the file reload last (it
    # replaces the file the other cases built in).
    ('valid', VALID, _ref('', view_follows=True, vertices=True, scene_struct=True, inside_loop=True,
                          kept_function=True, same_wrapper=True)),
    ('object_remove', OBJECT_REMOVE, _ref('compare read write collection call', before=True)),
    ('object_delete_ops', OBJECT_DELETE_OPS, _ref('read write kept_function', deleted=True)),
    ('mesh', MESH, _ref('collection item vector write write_vector index foreach')),
    ('material', MATERIAL, _ref('array_read array_write array_list tree_nodes tree_call tree_links')),
    ('image', IMAGE, _ref('array_read pixels_len pixels_write struct')),
    ('collection', COLLECTION, _ref('collection contains call kept_function', object_alive=True)),
    ('node_tree', NODE_TREE, _ref('nodes call links interface node')),
    ('scene', SCENE, _ref('struct_read struct_write settings embedded_collection vector')),
    ('evaluated', EVALUATED, _ref('read collection', before=True)),
    ('instance_object', INSTANCE_OBJECT, {'instances': 3, 'matrix': [REF], 'object': [REF]}),
    ('undo', UNDO, _ref('read collection', undone=True)),
    ('reload', RELOAD, _ref('compare collection struct object', new_file=True)),
)
