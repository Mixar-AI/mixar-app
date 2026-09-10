# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Discover native shader types in the built app and compare task values with RNA."""
import json
from test_parallel_node_app import app, PREFIX


def test_native_shader_catalog_matches_main_and_retires_bindings(app, tmp_path):
    oracle = tmp_path/'oracle.json'
    setup = f'''
import bpy,json
mat=bpy.data.materials.new('CatalogOracle')
nodes=mat.node_tree.nodes
nodes.clear()
catalog,rejected=[],[]
for name in sorted(dir(bpy.types)):
    cls=getattr(bpy.types,name)
    if not name.startswith('ShaderNode') or not isinstance(cls,type): continue
    if not issubclass(cls,bpy.types.ShaderNode) or not cls.is_registered_node_type(): continue
    try: node=nodes.new(name)
    except RuntimeError:
        rejected.append(name)
        continue
    cases=[]
    for side in ('inputs','outputs'):
        for index,socket in enumerate(getattr(node,side)):
            if socket.type not in ('VALUE','RGBA','VECTOR'): continue
            original=socket.default_value
            count=len(original) if hasattr(original,'__len__') else 1
            value=-0.25 if count==1 else [-0.25,0.125,0.5,1][:count]
            socket.default_value=value
            expected=socket.default_value
            if count!=1: expected=list(expected)
            cases.append(dict(side=side,index=index,value=value,expected=expected,count=count,
                              socket_type=socket.bl_idname))
    catalog.append(dict(kind=name,cases=cases))
    nodes.remove(node)
with open({str(oracle)!r},'w') as stream: json.dump(dict(catalog=catalog,rejected=rejected),stream)
'''
    app('oracle', ['--background','--factory-startup','--disable-autoexec',
                   '--python-exit-code','1','--python-expr',setup])
    catalog=json.loads(oracle.read_text())['catalog']
    kinds={row['kind'] for row in catalog}
    assert len(kinds)>70
    assert {'ShaderNodeTexNoise','ShaderNodeVectorMath','ShaderNodeMapping',
            'ShaderNodeMix','ShaderNodeTexImage','ShaderNodeGroup','ShaderNodeScript'} <= kinds
    program='''
import bpy
mat=bpy.data.materials.new('Catalog'+str(INDEX))
nodes=mat.node_tree.nodes
nodes.clear()
writes=0
for row in CATALOG:
    node=nodes.new(type=row['kind'])
    node.name=row['kind']
    node.label='Native catalog'
    node.location=(-100,100)
    assert nodes.get(row['kind']) is node and node.location==(-100,100)
    last=None
    for case in row['cases']:
        sockets=node.inputs if case['side']=='inputs' else node.outputs
        socket=sockets[case['index']]
        socket.default_value=case['value']
        actual=socket.default_value
        if case['count']!=1: actual=list(actual)
        assert actual==case['expected'], (row['kind'],case,actual)
        last=socket
        writes+=1
    nodes.remove(node)
    if last is not None:
        try: last.default_value
        except ReferenceError: pass
        else: raise AssertionError('Removed native shader socket survived')
assert len(nodes)==0
bpy.ops.mesh.primitive_cube_add(location=(INDEX*2,0,0))
bpy.context.active_object.data.materials.append(mat)
__result__={'types':len(CATALOG),'writes':writes}
'''
    scripts=[{'source':program.replace('CATALOG',repr(catalog[i::10])).replace('INDEX',str(i))}
             for i in range(10)]
    manifest=tmp_path/'input.json'
    manifest.write_text(json.dumps({'scripts':scripts}))
    output=tmp_path/'native'
    app('native', [*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert all(row['status']=='success' and row['publication_error'] is None for row in receipt['tasks'])
    assert len({row['native_thread_id'] for row in receipt['tasks']})==10
    assert sum(row['result']['types'] for row in receipt['tasks'])==len(kinds)
    count=sum(len(row['cases']) for row in catalog)
    assert sum(row['result']['writes'] for row in receipt['tasks'])==count
    assert receipt['native_node_values']['writes']==receipt['native_node_values']['reads']==count
    assert receipt['native_node_values']['remaining_writer_leases']==0


def test_cached_vector_socket_survives_native_operation_updates(app,tmp_path):
    program='''
import bpy
mat=bpy.data.materials.new('VectorOperations')
nodes=mat.node_tree.nodes
node=nodes.new('ShaderNodeVectorMath')
vector=node.inputs[0]
for index in range(100):
    vector.default_value=(-index/16,0.25,0.5)
    node.operation='LENGTH'
    assert vector.default_value==(-index/16,0.25,0.5)
    node.operation='ADD'
    assert vector.default_value==(-index/16,0.25,0.5)
__result__=True
'''
    manifest=tmp_path/'input.json';manifest.write_text(json.dumps({'scripts':[{'source':program}]}))
    output=tmp_path/'native'
    app('native',[*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert receipt['tasks'][0]['result'] is True
    assert receipt['native_node_values']['writes']==100
    assert receipt['native_node_values']['reads']==200


def test_native_shader_legacy_alias_uses_registered_target(app,tmp_path):
    program='''
import bpy
nodes=bpy.data.materials.new('LegacyAlias').node_tree.nodes
node=nodes.new('ShaderNodeBsdfGlossy')
socket=node.inputs['Roughness']
socket.default_value=0.375
assert socket.default_value==0.375
__result__=True
'''
    manifest=tmp_path/'input.json';manifest.write_text(json.dumps({'scripts':[{'source':program}]}))
    output=tmp_path/'native'
    app('native',[*PREFIX,'nogil',str(manifest),str(output)])
    receipt=json.loads((output/'result.json').read_text())
    assert receipt['tasks'][0]['result'] is True
    assert receipt['native_node_values']['writes']==receipt['native_node_values']['reads']==1
