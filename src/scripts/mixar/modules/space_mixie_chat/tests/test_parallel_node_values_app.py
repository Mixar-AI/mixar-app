# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native socket operations, lease overlap and same-owner whole-value writes."""
import json
import pytest
from test_parallel_node_app import app, PREFIX


@pytest.mark.parametrize('shared', [False, True])
def test_numeric_socket_native_access_and_owner_conflicts(app, tmp_path, shared):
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
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''
    app('fixture', ['--background', '--factory-startup', '--disable-autoexec',
                    '--python-exit-code', '1', '--python-expr', setup])
    program = '''
import bpy
index = INDEX
nodes = bpy.data.materials.get(NAME).node_tree.nodes
color = nodes['Color'].outputs[0]
value = nodes['Value'].outputs[0]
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
__result__ = index
'''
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
    assert activity['reads'] == activity['writes'] == 40000
    assert activity['remaining_writer_leases'] == 0
    # Counts prove 80,000 value operations did not go through Main. The peak
    # measures overlapping native write-lease intervals, not a speedup estimate.
    assert receipt['main_dispatch_executed'] <= 120
    assert activity['peak_writer_leases'] == 1 if shared else activity['peak_writer_leases'] >= 2
    check = f'''
import bpy
bpy.ops.wm.open_mainfile(filepath={str(output/'parallel-scripts.blend')!r})
for index in range({1 if shared else 10}):
    nodes = bpy.data.materials['Numeric'+str(index)].node_tree.nodes
    color = tuple(nodes['Color'].outputs[0].default_value)
    value = nodes['Value'].outputs[0].default_value
    assert len(set(color)) == 1 and color[0] in {{(i+1)/16 for i in range(10)}}
    assert value in {{i/16 for i in range(10)}}
    if {not shared}:
        assert color[0] == (index+1)/16 and value == index/16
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
