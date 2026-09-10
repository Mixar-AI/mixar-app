# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural shader pixels and Python-node callback rejection in an owned GUI."""
import json
from pathlib import Path
from PIL import Image

PREFIX='from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\n'
PROGRAM='''
import bpy
from time import thread_time
index=INDEX
nodes=bpy.data.materials.get('Procedural'+str(index)).node_tree.nodes
mapping=nodes['Mapping']
location=mapping.inputs['Location']
rotation=mapping.inputs['Rotation']
scale=mapping.inputs['Scale']
noise=nodes['Noise'].inputs['Scale']
for step in range(500):
    location.default_value=(index/16,-index/16,0.25)
    rotation.default_value=(0,0,0.125)
    scale.default_value=(2,3,1)
    noise.default_value=4+index/4
started=thread_time()
while thread_time()-started<6:
    checksum=0
    for step in range(10000): checksum=(checksum+step*step)%1000003
__result__={'cpu_seconds':thread_time()-started}
'''


def run(qa,out):
    out=Path(out).resolve();out.mkdir(exist_ok=False)
    verdict={'ok':False,'steps':qa.log}
    try:
        qa.step('prepare procedural shader scene',qa.eval,'''
import sys
assert not sys._is_gil_enabled()
for obj in list(bpy.data.objects): bpy.data.objects.remove(obj,do_unlink=True)
for index in range(10):
    mat=bpy.data.materials.new('Procedural'+str(index))
    tree=mat.node_tree;nodes=tree.nodes;nodes.clear()
    for kind,name in (('ShaderNodeTexCoord','Coordinates'),('ShaderNodeMapping','Mapping'),
                      ('ShaderNodeTexNoise','Noise'),('ShaderNodeEmission','Emission'),
                      ('ShaderNodeOutputMaterial','Output')):
        nodes.new(kind).name=name
    nodes['Noise'].inputs['Scale'].default_value=1
    tree.links.new(nodes['Coordinates'].outputs['Generated'],nodes['Mapping'].inputs['Vector'])
    tree.links.new(nodes['Mapping'].outputs['Vector'],nodes['Noise'].inputs['Vector'])
    tree.links.new(nodes['Noise'].outputs['Color'],nodes['Emission'].inputs['Color'])
    tree.links.new(nodes['Emission'].outputs[0],nodes['Output'].inputs['Surface'])
    bpy.ops.mesh.primitive_cube_add(size=1.5,location=(index%5*2,index//5*2,0))
    bpy.context.object.data.materials.append(mat)
scene=bpy.context.scene
camera=bpy.data.objects.new('ProceduralCamera',bpy.data.cameras.new('ProceduralCamera'))
scene.collection.objects.link(camera)
camera.location=(4,1,15);camera.data.type='ORTHO';camera.data.ortho_scale=12
scene.camera=camera;scene.render.engine='CYCLES';scene.cycles.device='CPU'
scene.cycles.samples=8;scene.cycles.use_denoising=False;scene.cycles.seed=0
scene.render.use_persistent_data=True
scene.render.resolution_x,scene.render.resolution_y=480,240
scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
scene.view_settings.view_transform='Standard';scene.view_settings.look='None'
bpy.context.view_layer.update()
bpy.ops.ed.undo_push(message='Before procedural shader workers')
''')
        def render(name):
            qa.step('render '+name,qa.eval,
                    f'bpy.context.scene.render.filepath={str(out/(name+".png"))!r}\nbpy.ops.render.render(write_still=True)')
        render('warm')
        scripts=[{'source':PROGRAM.replace('INDEX',str(i))} for i in range(10)]
        handle=qa.eval(PREFIX+f'result=batch.submit({scripts!r},timeout_seconds=90)')
        status=f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({handle})"
        qa.wait("all(bpy.data.materials['Procedural'+str(i)].node_tree.nodes['Noise'].inputs['Scale'].default_value==4+i/4 for i in range(10))",timeout=30)
        qa.eval(PREFIX+f"assert batch.status({handle})['state']=='running'")
        check='''
bpy.context.view_layer.update()
graph=bpy.context.evaluated_depsgraph_get()
for i in range(10):
    mat=bpy.data.materials['Procedural'+str(i)]
    for item in (mat,mat.evaluated_get(graph)):
        nodes=item.node_tree.nodes
        assert tuple(nodes['Mapping'].inputs['Location'].default_value)==(i/16,-i/16,0.25)
        assert tuple(nodes['Mapping'].inputs['Rotation'].default_value)==(0,0,0.125)
        assert tuple(nodes['Mapping'].inputs['Scale'].default_value)==(2,3,1)
        assert nodes['Noise'].inputs['Scale'].default_value==4+i/4
'''
        qa.step('check evaluated procedural inputs while workers run',qa.eval,check)
        qa.wait(status+"['state'] in ('finished','failed')",timeout=100)
        final=qa.eval(PREFIX+f'result=batch.status({handle})')
        (out/'receipt.json').write_text(json.dumps(final,indent=2))
        assert final['state']=='finished' and final['receipt']['ok'],final
        receipt=final['receipt']
        assert len({row['native_thread_id'] for row in receipt['tasks']})==10
        ratio=sum(row['result']['cpu_seconds'] for row in receipt['tasks'])/receipt['worker_wall_seconds']
        assert ratio>1.5,ratio
        assert receipt['main_dispatch_executed']<=200
        render('native')
        qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True}}])
        qa.eval("assert all(bpy.data.materials['Procedural'+str(i)].node_tree.nodes['Noise'].inputs['Scale'].default_value==1 for i in range(10))")
        qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True,'shift':True}}])
        qa.eval(check)
        project=out/'procedural.blend'
        qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(project)!r})')
        qa.eval('''
for i in range(10):
    nodes=bpy.data.materials['Procedural'+str(i)].node_tree.nodes
    nodes['Mapping'].inputs['Location'].default_value=(0,0,0)
    nodes['Mapping'].inputs['Rotation'].default_value=(0,0,0)
    nodes['Mapping'].inputs['Scale'].default_value=(1,1,1)
    nodes['Noise'].inputs['Scale'].default_value=1
''')
        render('reset')
        qa.eval('''
for i in range(10):
    nodes=bpy.data.materials['Procedural'+str(i)].node_tree.nodes
    nodes['Mapping'].inputs['Location'].default_value=(i/16,-i/16,0.25)
    nodes['Mapping'].inputs['Rotation'].default_value=(0,0,0.125)
    nodes['Mapping'].inputs['Scale'].default_value=(2,3,1)
    nodes['Noise'].inputs['Scale'].default_value=4+i/4
''')
        render('rna')
        pixels={name:Image.open(out/(name+'.png')).convert('RGB').tobytes()
                for name in ('warm','native','reset','rna')}
        assert pixels['native']==pixels['rna'] and pixels['warm']==pixels['reset']
        assert pixels['native']!=pixels['warm']
        qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(project)!r},load_ui=False,use_scripts=False)')
        qa.eval(check);render('reopened')
        assert Image.open(out/'reopened.png').convert('RGB').tobytes()==pixels['native']
        reject_callbacks(qa,out)
        verdict.update(ok=True,workers=10,cpu_over_wall=ratio,native_matches_rna_pixels=True,
                       undo_redo=True,reopened=True,python_callbacks_rejected=True,project=str(project))
    finally:
        (out/'verdict.json').write_text(json.dumps(verdict,indent=2))


def reject_callbacks(qa,out):
    qa.step('register a Python shader with observable callbacks',qa.eval,'''
bpy.app.driver_namespace['shader_callback_counts']={'poll':0,'init':0}
class ShaderNodeTaskCallbackProbe(bpy.types.ShaderNode):
    bl_idname='ShaderNodeTaskCallbackProbe'
    bl_label='Task callback probe'
    @classmethod
    def poll(cls,tree):
        bpy.app.driver_namespace['shader_callback_counts']['poll']+=1
        return True
    def init(self,context):
        bpy.app.driver_namespace['shader_callback_counts']['init']+=1
bpy.utils.register_class(ShaderNodeTaskCallbackProbe)
bpy.app.driver_namespace['shader_callback_class']=ShaderNodeTaskCallbackProbe
''')
    try:
        source="""
import bpy
nodes=bpy.data.materials.get('Procedural0').node_tree.nodes
before=len(nodes)
for kind in ('ShaderNodeTaskCallbackProbe','GeometryNodeJoinGeometry','CompositorNodeBlur','NoSuchShaderNode'):
    try: nodes.new(kind)
    except RuntimeError: pass
    else: raise AssertionError('Non-native shader type accepted')
assert len(nodes)==before
__result__=True
"""
        handle=qa.eval(PREFIX+f'result=batch.submit([{{"source":{source!r}}}],timeout_seconds=30)')
        status=f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({handle})"
        qa.wait(status+"['state'] in ('finished','failed')",timeout=40)
        final=qa.eval(PREFIX+f'result=batch.status({handle})')
        assert final['receipt']['ok'] and final['receipt']['tasks'][0]['result'] is True,final
        counts=qa.eval("result=dict(bpy.app.driver_namespace['shader_callback_counts'])")
        assert counts=={'poll':0,'init':0},counts
        qa.step('insert custom node on Main and reject worker graph access',qa.eval,'''
bpy.data.materials['Procedural0'].node_tree.nodes.new('ShaderNodeTaskCallbackProbe')
assert bpy.app.driver_namespace['shader_callback_counts']['init']==1
''')
        counts=qa.eval("result=dict(bpy.app.driver_namespace['shader_callback_counts'])")
        blocked="import bpy\nmat=bpy.data.materials.get('Procedural0')\ntry: mat.node_tree\nexcept RuntimeError: __result__=True\nelse: raise AssertionError('Python graph accepted')"
        handle=qa.eval(PREFIX+f'result=batch.submit([{{"source":{blocked!r}}}],timeout_seconds=30)')
        status=f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({handle})"
        qa.wait(status+"['state'] in ('finished','failed')",timeout=40)
        final=qa.eval(PREFIX+f'result=batch.status({handle})')
        assert final['receipt']['ok'] and final['receipt']['tasks'][0]['result'] is True,final
        assert qa.eval("result=dict(bpy.app.driver_namespace['shader_callback_counts'])")==counts
        (out/'callback-refusal.json').write_text(json.dumps({'creation_callbacks':{'poll':0,'init':0},
            'main_control_callbacks':counts,'existing_graph_blocked':True},indent=2))
    finally:
        qa.eval('''
tree=bpy.data.materials['Procedural0'].node_tree
for node in list(tree.nodes):
    if node.bl_idname=='ShaderNodeTaskCallbackProbe': tree.nodes.remove(node)
bpy.utils.unregister_class(bpy.app.driver_namespace.pop('shader_callback_class'))
bpy.app.driver_namespace.pop('shader_callback_counts',None)
''')
