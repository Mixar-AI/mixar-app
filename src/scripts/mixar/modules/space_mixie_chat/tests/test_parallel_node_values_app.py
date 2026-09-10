# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native socket operations, lease overlap and same-owner whole-value writes."""
import json
import pytest
from test_parallel_node_app import app, PREFIX


@pytest.mark.parametrize('shared', [False, True])
@pytest.mark.parametrize('surface', ['outputs', 'inputs'])
def test_numeric_socket_native_access_and_owner_conflicts(app, tmp_path, shared, surface):
    fixture = tmp_path/'numeric.blend'
    setup = f'''
import bpy
for index in range({1 if shared else 10}):
    mat = bpy.data.materials.new('Numeric'+str(index))
    mat.use_fake_user = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    nodes.new('ShaderNodeRGB').name = 'Color'
    nodes.new('ShaderNodeValue').name = 'Value'
    nodes.new('ShaderNodeBsdfPrincipled').name = 'Principled'
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''
    app('fixture', ['--background', '--factory-startup', '--disable-autoexec',
                    '--python-exit-code', '1', '--python-expr', setup])
    program = '''
import bpy
index = INDEX
nodes = bpy.data.materials.get(NAME).node_tree.nodes
color = COLOR
value = VALUE
vector = nodes['Principled'].inputs['Subsurface Radius'] if INPUTS else None
for step in range(2000):
    color.default_value = ((index+1)/16,)*4
    snapshot = color.default_value
    assert snapshot[0] == snapshot[1] == snapshot[2] == snapshot[3]
    assert snapshot[0] in tuple((i+1)/16 for i in range(10))
    value.default_value = index/16
    number = value.default_value
    assert number in tuple(i/16 for i in range(10))
    if INDEPENDENT:
        assert snapshot[0] == (index+1)/16 and number == index/16
    if vector is not None:
        vector.default_value = (-(index+1)/16,)*3
        coordinates = vector.default_value
        assert len(set(coordinates)) == 1 and coordinates[0] in tuple(-(i+1)/16 for i in range(10))
        if INDEPENDENT:
            assert coordinates == (-(index+1)/16,)*3
__result__ = index
'''
    inputs = surface == 'inputs'
    color = "nodes['Principled'].inputs['Base Color']" if inputs else "nodes['Color'].outputs[0]"
    value = "nodes['Principled'].inputs['Roughness']" if inputs else "nodes['Value'].outputs[0]"
    program = program.replace('COLOR', color).replace('VALUE', value).replace('INPUTS', repr(inputs))
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [
        {'source': program.replace('INDEX', str(i)).replace('NAME', repr('Numeric'+str(0 if shared else i)))
         .replace('INDEPENDENT', repr(not shared))} for i in range(10)]}))
    output = tmp_path/'native'
    app('native', [*PREFIX, 'nogil', str(manifest), str(output)])
    receipt = json.loads((output/'result.json').read_text())
    assert all(row['status'] == 'success' for row in receipt['tasks'])
    assert len({row['native_thread_id'] for row in receipt['tasks']}) == 10
    activity = receipt['native_node_values']
    assert activity['reads'] == activity['writes'] == (60000 if inputs else 40000)
    assert activity['remaining_writer_leases'] == 0
    # Counts prove these value operations did not go through Main. The peak
    # measures overlapping native write-lease intervals, not a speedup estimate.
    assert receipt['main_dispatch_executed'] <= 120
    assert activity['peak_writer_leases'] == 1 if shared else activity['peak_writer_leases'] >= 2
    check = f'''
import bpy
bpy.ops.wm.open_mainfile(filepath={str(output/'parallel-scripts.blend')!r})
for index in range({1 if shared else 10}):
    nodes = bpy.data.materials['Numeric'+str(index)].node_tree.nodes
    color = tuple({color}.default_value)
    value = {value}.default_value
    assert len(set(color)) == 1 and color[0] in {{(i+1)/16 for i in range(10)}}
    assert value in {{i/16 for i in range(10)}}
    if {not shared}:
        assert color[0] == (index+1)/16 and value == index/16
    if {inputs}:
        vector = tuple(nodes['Principled'].inputs['Subsurface Radius'].default_value)
        assert len(set(vector)) == 1 and vector[0] in {{-(i+1)/16 for i in range(10)}}
        if {not shared}: assert vector == (-(index+1)/16,)*3
'''
    app('reopen', ['--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python-expr', check])


def test_native_socket_number_conversion_and_rejections(app, tmp_path):
    program = '''
import bpy
nodes = bpy.data.materials.new('Numbers').node_tree.nodes
color = nodes.new('ShaderNodeRGB').outputs[0]
value = nodes.new('ShaderNodeValue').outputs[0]
color.default_value = [-2, 0.25, 2, 3]
assert color.default_value == (0, 0.25, 2, 3)
value.default_value = -3.25
assert value.default_value == -3.25
for invalid in (float('nan'), float('inf'), 1e100):
    try:
        value.default_value = invalid
    except ValueError:
        pass
    else:
        raise AssertionError('Invalid number accepted')
assert value.default_value == -3.25
try:
    color.default_value = (1, 2, 3)
except ValueError:
    pass
else:
    raise AssertionError('Wrong color size accepted')
assert color.default_value == (0, 0.25, 2, 3)
value.default_value = True
assert value.default_value == 1
__result__ = True
'''
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'scripts': [{'source': program}]}))
    output = tmp_path/'numbers'
    app('numbers', [*PREFIX, 'nogil', str(manifest), str(output)])
    receipt = json.loads((output/'result.json').read_text())
    assert receipt['tasks'][0]['result'] is True
    assert receipt['native_node_values']['writes'] == 3


def test_native_shader_values_match_main_rna_assignments(app, tmp_path):
    fixture, oracle = tmp_path/'oracle.blend', tmp_path/'oracle.json'
    setup = f'''
import bpy,json
mat = bpy.data.materials.new('SocketOracle')
mat.use_fake_user = True
nodes = mat.node_tree.nodes
nodes.clear()
cases = []
for kind in ('ShaderNodeValue','ShaderNodeRGB','ShaderNodeMath','ShaderNodeEmission',
             'ShaderNodeBsdfPrincipled','ShaderNodeOutputMaterial'):
    node = nodes.new(kind)
    node.name = kind
    for side in ('inputs','outputs'):
        for index,socket in enumerate(getattr(node,side)):
            if socket.type not in ('VALUE','RGBA','VECTOR'): continue
            original = socket.default_value
            count = len(original) if hasattr(original,'__len__') else 1
            values = (-2, 3.5, True) if count == 1 else (
                [-2,3.5,-5,2][:count], [0.125,0.25,0.5,1][:count], [True]*count)
            for value in values:
                socket.default_value = value
                actual = socket.default_value
                expected = list(actual) if count != 1 else actual
                cases.append(dict(node=kind,side=side,index=index,value=value,expected=expected,
                                  socket_type=socket.bl_idname,components=count))
with open({str(oracle)!r},'w') as stream: json.dump(cases,stream)
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''
    app('oracle', ['--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '1', '--python-expr', setup])
    cases = json.loads(oracle.read_text())
    assert len(cases) > 90
    assert {'NodeSocketFloat', 'NodeSocketFloatFactor', 'NodeSocketColor', 'NodeSocketVector'} <= {
        case['socket_type'] for case in cases}
    program = f'''
import bpy
nodes = bpy.data.materials.get('SocketOracle').node_tree.nodes
results = []
for case in {cases!r}:
    node = nodes[case['node']]
    sockets = node.inputs if case['side'] == 'inputs' else node.outputs
    socket = sockets[case['index']]
    socket.default_value = case['value']
    actual = socket.default_value
    if case['components'] != 1: actual = list(actual)
    assert actual == case['expected'], (case,actual)
    results.append(actual)
vector = nodes['ShaderNodeBsdfPrincipled'].inputs['Subsurface Radius']
before = vector.default_value
for invalid in ((1,2), (1,2,3,4), (1,float('nan'),3), (1,float('inf'),3)):
    try:
        vector.default_value = invalid
    except ValueError:
        pass
    else:
        raise AssertionError('Invalid vector accepted')
    assert vector.default_value == before
__result__ = results
'''
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file': str(fixture), 'scripts': [{'source': program}]}))
    output = tmp_path/'native'
    app('native', [*PREFIX, 'nogil', str(manifest), str(output)])
    receipt = json.loads((output/'result.json').read_text())
    row = receipt['tasks'][0]
    assert row['status'] == 'success' and row['publication_error'] is None
    assert row['result'] == [case['expected'] for case in cases]
    assert receipt['native_node_values']['writes'] == len(cases)
    assert receipt['native_node_values']['reads'] == len(cases) + 5
