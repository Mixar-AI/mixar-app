# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real parallel shader-node authoring with stale bindings and rendered proof."""
import json
import os
from pathlib import Path
import subprocess

import pytest

PREFIX = ['--background', '--factory-startup', '--disable-autoexec', '--', '--mixar-parallel-scripts']
PROGRAM = '''
import bpy
from time import thread_time
index = INDEX
mat = bpy.data.materials.new('NodeMaterial'+str(index))
mat.use_nodes = True
assert mat.use_nodes
tree = mat.node_tree
assert tree is mat.node_tree
nodes = tree.nodes
nodes.clear()
create = nodes.new
rgb = create(type='ShaderNodeRGB')
rgb.name = 'Color'
rgb.label = 'Worker color'
rgb.location = (-400, 0)
assert rgb.location == (-400, 0)
color = ((index+1)/16, (10-index)/16, 0.25, 1)
rgb.outputs[0].default_value = color
assert rgb.outputs[0].default_value == color
assert nodes.get('Color') is rgb
assert nodes['Color'] is rgb
assert nodes.get('Absent') is None
emission = create('ShaderNodeEmission')
emission.name = 'Emission'
out = create('ShaderNodeOutputMaterial')
value = create('ShaderNodeValue')
value.outputs[0].default_value = 0.5
math = create('ShaderNodeMath')
math.operation = 'MULTIPLY'
math.inputs[1].default_value = 2
link = tree.links.new
edge = link(rgb.outputs[0], emission.inputs['Color'])
remove_link = tree.links.remove
remove_link(edge)
try:
    remove_link(edge)
except ReferenceError:
    pass
else:
    raise AssertionError('Removed link remained usable')
link(rgb.outputs[0], emission.inputs['Color'])
link(value.outputs[0], math.inputs[0])
link(math.outputs[0], emission.inputs.get('Strength'))
link(emission.outputs[0], out.inputs['Surface'])
assert len(nodes) == 5 and len(tree.links) == 4
temporary = create('ShaderNodeValue')
old_socket = temporary.outputs[0]
nodes.remove(temporary)
for action in (lambda: temporary.name, lambda: old_socket.default_value):
    try:
        action()
    except ReferenceError:
        pass
    else:
        raise AssertionError('Deleted node/socket remained usable')
other_mat = bpy.data.materials.new('OtherNodeMaterial'+str(index))
other = other_mat.node_tree.nodes.new('ShaderNodeValue')
other_mat.node_tree.links.clear()
try:
    link(other.outputs[0], emission.inputs['Strength'])
except ValueError:
    pass
else:
    raise AssertionError('Cross-tree socket accepted')
bpy.ops.mesh.primitive_cube_add(size=1, location=(index%5*2,index//5*2,0))
obj = bpy.context.active_object
obj.data.materials.append(mat)
started = thread_time()
checksum = index+1
for step in range(2000000):
    checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
cpu = thread_time()-started
__result__ = {'object': obj, 'material': mat, 'cpu_seconds': cpu, 'checksum': checksum}
'''


@pytest.fixture
def app(tmp_path):
    executable = os.environ.get('MIXAR_TEST_PARALLEL_APP')
    if not executable:
        pytest.skip('Set MIXAR_TEST_PARALLEL_APP to the experimental build')
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path/'resources'),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path/'history'))
    def run(name, args, expected=0):
        value = subprocess.run([executable, *args], env=env, capture_output=True, text=True, timeout=180)
        (tmp_path/f'{name}.log').write_text(value.stdout+value.stderr)
        assert value.returncode == expected, value.stdout+value.stderr
        return value
    return run


def test_parallel_shader_nodes_reopen_and_render(app, tmp_path):
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'scripts': [
        {'filename': f'nodes-{i}.py', 'source': PROGRAM.replace('INDEX', str(i))} for i in range(10)]}))
    outputs = []
    for mode in ('gil', 'nogil'):
        output = tmp_path/mode
        app(mode, [*PREFIX, mode, str(manifest), str(output)])
        receipt = json.loads((output/'result.json').read_text())
        rows = receipt['tasks']
        assert len(rows) == len({row['native_thread_id'] for row in rows}) == 10
        assert all(row['status'] == 'success' and row['serialization_error'] is None for row in rows), rows
        assert all(row['publication_error'] is None for row in rows)
        assert all(any(item['shading'] for item in row['affected_ids']) for row in rows)
        ratio = sum(row['result']['cpu_seconds'] for row in rows)/receipt['worker_wall_seconds']
        (output/'timing.json').write_text(json.dumps({'cpu_over_wall': ratio, 'scope': 'synthetic Python overlap'}))
        assert ratio < 1.1 if mode == 'gil' else ratio > 1.25
        outputs.append(str(output))
    probe = Path(__file__).with_name('parallel_node_reopen_probe.py')
    app('reopen-render', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
                        '--python', str(probe), '--', str(tmp_path/'reopened'), *outputs])
    from PIL import Image
    a, b = [Image.open(tmp_path/'reopened'/f'{mode}.png').convert('RGB') for mode in ('gil', 'nogil')]
    assert a.size == b.size and a.tobytes() == b.tobytes()
    # Distinct lit regions must actually reach the image, not merely graph state.
    for index in range(10):
        # Orthographic width 12; camera centered on (4,1), square pixels.
        x = round((index % 5 * 2 - 4) / 12 * a.width + a.width/2)
        y = round(a.height/2 - (index // 5 * 2 - 1) / 12 * a.width)
        pixel = a.getpixel((x, y))
        assert min(pixel) > 40, (index, pixel)
        assert (pixel[0] < pixel[1]) if index < 4 else (pixel[0] > pixel[1]) if index > 5 else True


def test_shared_node_values_and_partial_failure(app, tmp_path):
    fixture = tmp_path/'shared.blend'
    setup = f'''
import bpy
mat = bpy.data.materials.new('SharedNodes')
mat.use_fake_user = True
mat.node_tree.nodes.clear()
mat.node_tree.nodes.new('ShaderNodeRGB').name = 'SharedColor'
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''
    app('fixture', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1', '--python-expr', setup])
    program = '''
import bpy
index = INDEX
mat = bpy.data.materials.get('SharedNodes')
tree = mat.node_tree
socket = tree.nodes['SharedColor'].outputs[0]
for step in range(50):
    socket.default_value = (index/16,)*4
    color = socket.default_value
    assert color[0] == color[1] == color[2] == color[3]
node = tree.nodes.new('ShaderNodeValue')
node.name = 'WorkerValue'+str(index)
node.outputs[0].default_value = index/16
if index == 0:
    raise ValueError('after graph edit')
__result__ = index
'''
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [
        {'source': program.replace('INDEX', str(i))} for i in range(10)]}))
    output = tmp_path/'shared'
    app('shared', [*PREFIX, 'nogil', str(manifest), str(output)], expected=1)
    rows = json.loads((output/'result.json').read_text())['tasks']
    assert rows[0]['error'] == {'type': 'ValueError', 'message': 'after graph edit'}
    assert all(row['status'] == 'success' for row in rows[1:])
    assert all(any(item['shading'] for item in row['affected_ids']) for row in rows)
    check = f'''
import bpy
bpy.ops.wm.open_mainfile(filepath={str(output/'parallel-scripts.blend')!r})
tree = bpy.data.materials['SharedNodes'].node_tree
assert len(tree.nodes) == 11
color = tuple(tree.nodes['SharedColor'].outputs[0].default_value)
assert len(set(color)) == 1 and color[0] in {{i/16 for i in range(10)}}
for i in range(10):
    assert tree.nodes['WorkerValue'+str(i)].outputs[0].default_value == i/16
'''
    app('reopen-shared', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1', '--python-expr', check])


def test_linked_node_mutations_are_rejected(app, tmp_path):
    library, fixture = tmp_path/'library.blend', tmp_path/'fixture.blend'
    setup = f'''
import bpy
mat=bpy.data.materials.new('LinkedNodes')
mat.node_tree.nodes.clear()
mat.node_tree.nodes.new('ShaderNodeValue').outputs[0].default_value=0.125
bpy.data.libraries.write({str(library)!r}, {{mat}})
bpy.data.materials.remove(mat)
with bpy.data.libraries.load({str(library)!r}, link=True) as (source,target):
    target.materials=['LinkedNodes']
bpy.context.active_object.data.materials.append(target.materials[0])
assert target.materials[0].library is not None
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''
    app('linked-fixture', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1', '--python-expr', setup])
    program = '''
import bpy
tree=bpy.data.materials.get('LinkedNodes').node_tree
node=tree.nodes['Value']
assert node.outputs[0].default_value==0.125
failures=0
for action in (lambda: tree.nodes.new('ShaderNodeValue'), lambda: tree.nodes.clear(), lambda: tree.nodes.remove(node)):
    try:
        action()
    except RuntimeError:
        failures+=1
try:
    node.outputs[0].default_value=0.75
except RuntimeError:
    failures+=1
assert failures==4 and len(tree.nodes)==1 and node.outputs[0].default_value==0.125
__result__=failures
'''
    manifest=tmp_path/'linked.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [{'source': program}]}))
    output=tmp_path/'linked'
    app('linked', [*PREFIX, 'nogil', str(manifest), str(output)])
    row=json.loads((output/'result.json').read_text())['tasks'][0]
    assert row['status']=='success' and row['result']==4
