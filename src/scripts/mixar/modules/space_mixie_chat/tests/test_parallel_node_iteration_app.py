# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Membership snapshots never retain a native RNA cursor across worker edits."""
import json
import pytest
from test_parallel_node_app import app, PREFIX


@pytest.mark.parametrize('mode',['gil','nogil'])
def test_node_socket_and_link_iteration_while_removing(app,tmp_path,mode):
    program='''
import bpy
mat=bpy.data.materials.new('Iteration'+str(INDEX))
tree=mat.node_tree
nodes=tree.nodes
for node in nodes: nodes.remove(node)
assert list(nodes)==[] and list(tree.links)==[]
for name in ('First','Second','Third'):
    node=nodes.new('ShaderNodeMath')
    node.name=name
assert [node.name for node in nodes]==['First','Second','Third']
iterator=iter(nodes)
assert iter(iterator) is iterator
added=nodes.new('ShaderNodeValue')
added.name='Later'
assert [node.name for node in iterator]==['First','Second','Third']
assert next(iterator,None) is None and next(iterator,None) is None
math=nodes['First']
inputs=list(math.inputs)
assert len(inputs)==len(math.inputs)
for index,socket in enumerate(inputs): socket.default_value=index/16
assert [socket.default_value for socket in math.inputs]==[index/16 for index in range(len(inputs))]
assert len(list(math.outputs))==len(math.outputs)
edges=tree.links
edges.new(nodes['First'].outputs[0],nodes['Second'].inputs[0])
edges.new(nodes['Second'].outputs[0],nodes['Third'].inputs[0])
old=list(edges)
assert len(old)==2
for edge in edges: edges.remove(edge)
assert len(edges)==0
for edge in old:
    try: edges.remove(edge)
    except ReferenceError: pass
    else: raise AssertionError('Deleted snapshot link remained usable')
sockets=iter(math.inputs)
nodes.remove(math)
stale=0
for socket in sockets:
    try: socket.default_value
    except ReferenceError: stale+=1
    else: raise AssertionError('Deleted snapshot socket remained usable')
assert stale==len(inputs)
remaining=tuple(nodes)
for node in nodes: nodes.remove(node)
assert len(nodes)==0
for node in remaining:
    try: node.name
    except ReferenceError: pass
    else: raise AssertionError('Deleted snapshot node remained usable')
__result__=True
'''
    manifest=tmp_path/'input.json'
    manifest.write_text(json.dumps({'scripts':[{'source':program.replace('INDEX',str(i))} for i in range(10)]}))
    output=tmp_path/'result'
    app('iteration',[*PREFIX,mode,str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert len({r['native_thread_id'] for r in receipt['tasks']})==10
    assert all(r['status']=='success' and r['result'] is True and r['publication_error'] is None
               for r in receipt['tasks'])


def test_peer_replaces_node_after_snapshot_before_iteration(app,tmp_path):
    fixture=tmp_path/'shared.blend'
    app('fixture',['--background','--factory-startup','--disable-autoexec','--python-exit-code','1',
        '--python-expr',f'''
import bpy
mat=bpy.data.materials.new('IterationShared');mat.use_fake_user=True
nodes=mat.node_tree.nodes;nodes.clear()
for name in ('Control','Victim','Keep'): nodes.new('ShaderNodeValue').name=name
nodes['Control'].outputs[0].default_value=0
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''])
    reader='''
import bpy
nodes=bpy.data.materials.get('IterationShared').node_tree.nodes
control=nodes['Control'].outputs[0]
snapshot=iter(nodes)
control.default_value=1
while control.default_value!=2: pass
names=[]
stale=0
for node in snapshot:
    try: names.append(node.name)
    except ReferenceError: stale+=1
assert names==['Control','Keep'] and stale==1
assert [node.name for node in nodes]==['Control','Keep','Replacement']
__result__={'names':names,'stale':stale}
'''
    writer='''
import bpy
nodes=bpy.data.materials.get('IterationShared').node_tree.nodes
control=nodes['Control'].outputs[0]
while control.default_value!=1: pass
nodes.remove(nodes['Victim'])
nodes.new('ShaderNodeValue').name='Replacement'
control.default_value=2
__result__=True
'''
    manifest=tmp_path/'input.json';manifest.write_text(json.dumps({'blend_file':str(fixture),
        'timeout_seconds':30,'scripts':[{'source':reader},{'source':writer}]}))
    output=tmp_path/'result'
    app('peer',[*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert all(r['status']=='success' and r['publication_error'] is None for r in receipt['tasks'])
    assert receipt['tasks'][0]['result']=={'names':['Control','Keep'],'stale':1}


def test_oversized_snapshot_refuses_before_consuming_binding_budget(app,tmp_path):
    fixture=tmp_path/'large.blend'
    app('fixture',['--background','--factory-startup','--disable-autoexec','--python-exit-code','1',
        '--python-expr',f'''
import bpy
mat=bpy.data.materials.new('IterationLarge');mat.use_fake_user=True
nodes=mat.node_tree.nodes;nodes.clear()
for index in range(513): nodes.new('ShaderNodeValue').name='Value'+str(index)
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''])
    source='''
import bpy
nodes=bpy.data.materials.get('IterationLarge').node_tree.nodes
try: iter(nodes)
except RuntimeError: pass
else: raise AssertionError('Oversized node snapshot accepted')
assert len(nodes)==513
value=nodes['Value0'].outputs[0]
value.default_value=0.375
assert value.default_value==0.375
__result__=True
'''
    manifest=tmp_path/'input.json';manifest.write_text(json.dumps({'blend_file':str(fixture),
        'scripts':[{'source':source}]}))
    output=tmp_path/'result'
    app('large',[*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert receipt['tasks'][0]['result'] is True
    assert receipt['native_node_values']['writes']==1


def test_partial_snapshot_binding_exhaustion_preserves_existing_handle(app,tmp_path):
    fixture=tmp_path/'partial.blend'
    app('fixture',['--background','--factory-startup','--disable-autoexec','--python-exit-code','1',
        '--python-expr',f'''
import bpy
mat=bpy.data.materials.new('IterationPartial');mat.use_fake_user=True
nodes=mat.node_tree.nodes;nodes.clear()
for index in range(511): nodes.new('ShaderNodeValue').name='Value'+str(index)
bpy.ops.wm.save_as_mainfile(filepath={str(fixture)!r})
'''])
    source='''
import bpy
nodes=bpy.data.materials.get('IterationPartial').node_tree.nodes
value=nodes['Value0'].outputs[0]
before=value.default_value
try: iter(nodes)
except RuntimeError as error:
    assert 'binding limit' in str(error)
else: raise AssertionError('Partial snapshot exceeded the binding budget')
assert len(nodes)==511 and value.default_value==before
value.default_value=0.625
assert value.default_value==0.625
__result__=True
'''
    manifest=tmp_path/'input.json';manifest.write_text(json.dumps({'blend_file':str(fixture),
        'scripts':[{'source':source}]}))
    output=tmp_path/'result'
    app('partial',[*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert receipt['tasks'][0]['result'] is True and receipt['tasks'][0]['publication_error'] is None
    assert receipt['native_node_values']['writes']==1
