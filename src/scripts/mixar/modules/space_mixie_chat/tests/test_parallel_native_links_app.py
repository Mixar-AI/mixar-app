# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native unlink counters, shared-owner exclusion and deferred allocation cleanup."""
import json
import pytest
from test_parallel_node_app import app, PREFIX


def fixture(app, tmp_path, materials, links, dense=False):
    path = tmp_path/'links.blend'
    app('fixture', ['--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
                   '--python-expr', f'''
import bpy
for index in range({materials}):
    if {dense} and index:
        mat=bpy.data.materials['Unlink0'].copy();mat.name='Unlink'+str(index);mat.use_fake_user=True
        continue
    mat=bpy.data.materials.new('Unlink'+str(index));mat.use_fake_user=True
    tree=mat.node_tree;tree.nodes.clear()
    source=tree.nodes.new('ShaderNodeValue');target=tree.nodes.new('ShaderNodeMath')
    if {dense}:
        for step in range(2000): tree.nodes.new('ShaderNodeMath')
        target=tree.nodes.new('ShaderNodeMath')
    for step in range({links}):
        tree.links.new(source.outputs[0],target.inputs[0],verify_limits=False)
    assert len(tree.links)=={links}
bpy.ops.wm.save_as_mainfile(filepath={str(path)!r})
'''])
    return path


@pytest.mark.parametrize('shared', [False, True])
def test_ten_native_clear_leases_and_memory_cleanup(app, tmp_path, shared):
    blend = fixture(app, tmp_path, 1 if shared else 10, 2000, dense=True)
    program = '''
import bpy
from time import thread_time
links=bpy.data.materials.get(NAME).node_tree.links
clear=links.clear
started=thread_time()
value=0
while thread_time()-started < 0.25:
    for step in range(1000): value=(value+step)%100003
clear()
__result__=True
'''
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'blend_file':str(blend),'scripts':[
        {'source':program.replace('NAME',repr('Unlink'+str(0 if shared else i)))} for i in range(10)]}))
    output=tmp_path/'native'
    app('native',[*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert all(r['status']=='success' and r['publication_error'] is None for r in receipt['tasks'])
    assert len({r['native_thread_id'] for r in receipt['tasks']})==10
    activity=receipt['native_node_links']
    assert activity['calls']==10 and activity['removed']==activity['freed']==(2000 if shared else 20000)
    assert activity['remaining_writer_leases']==0
    assert activity['peak_writer_leases']==1 if shared else activity['peak_writer_leases']>=2
    assert receipt['main_dispatch_executed']<=50
    app('verify',['--background','--factory-startup','--disable-autoexec','--python-exit-code','1',
        '--python-expr',f'''
import bpy
bpy.ops.wm.open_mainfile(filepath={str(output/'parallel-scripts.blend')!r})
for index in range({1 if shared else 10}):
    tree=bpy.data.materials['Unlink'+str(index)].node_tree
    assert len(tree.links)==0 and len(tree.nodes)==2003
'''])


def test_clear_capacity_refuses_before_mutation(app,tmp_path):
    blend=fixture(app,tmp_path,1,2049)
    program='''
import bpy
links=bpy.data.materials.get('Unlink0').node_tree.links
try: links.clear()
except RuntimeError as error: assert 'capacity' in str(error)
else: raise AssertionError('Oversized retirement accepted')
assert len(links)==2049
edge=links[0]
links.remove(edge)
try: links.remove(edge)
except ReferenceError: pass
else: raise AssertionError('Retired link remained valid')
assert len(links)==2048
__result__=True
'''
    manifest=tmp_path/'input.json';manifest.write_text(json.dumps({'blend_file':str(blend),'scripts':[{'source':program}]}))
    output=tmp_path/'native';app('native',[*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert receipt['tasks'][0]['status']=='success'
    assert receipt['native_node_links']['removed']==receipt['native_node_links']['freed']==1


@pytest.mark.parametrize('failure',['exception','timeout'])
def test_failure_after_unlink_drains_retired_storage(app,tmp_path,failure):
    blend=fixture(app,tmp_path,1,30)
    ending="raise ValueError('after native unlink')" if failure=='exception' else 'while True: value=1'
    program="import bpy\nbpy.data.materials.get('Unlink0').node_tree.links.clear()\n"+ending
    manifest=tmp_path/'input.json';manifest.write_text(json.dumps({'blend_file':str(blend),
        'timeout_seconds':2,'scripts':[{'source':program}]}))
    output=tmp_path/'native';app('native',[*PREFIX,'nogil',str(manifest),str(output)],expected=1)
    receipt=json.loads((output/'result.json').read_text())
    row=receipt['tasks'][0]
    assert row['status']!='success' and row['publication_error'] is None
    assert row['error']['type']==('ValueError' if failure=='exception' else 'TimeoutError')
    assert receipt['native_node_links']['removed']==receipt['native_node_links']['freed']==30
