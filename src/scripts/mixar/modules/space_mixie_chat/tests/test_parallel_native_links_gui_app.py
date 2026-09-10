# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Warm shader publication, Main alias retirement and undo after native unlink."""
import json
from PIL import Image
from test_parallel_rna_constructor_app import qa


def test_native_unlink_warm_shader_and_main_aliases(qa,tmp_path):
    qa.eval('''
import bpy,sys
assert not sys._is_gil_enabled()
for obj in list(bpy.data.objects): bpy.data.objects.remove(obj,do_unlink=True)
retained=[]
for i in range(10):
    mat=bpy.data.materials.new('UnlinkGui'+str(i));tree=mat.node_tree;nodes=tree.nodes;nodes.clear()
    source=nodes.new('ShaderNodeRGB');source.name='Source';source.outputs[0].default_value=(1,0,0,1)
    emission=nodes.new('ShaderNodeEmission');emission.name='Emission';emission.inputs['Color'].default_value=(0,1,0,1)
    output=nodes.new('ShaderNodeOutputMaterial')
    edge=tree.links.new(source.outputs[0],emission.inputs['Color'])
    retained.append((edge,tree.links[0],bpy.types.bpy_struct(edge)))
    tree.links.new(emission.outputs[0],output.inputs['Surface'])
    bpy.ops.mesh.primitive_cube_add(size=1.5,location=(i%5*2,i//5*2,0))
    bpy.context.object.data.materials.append(mat)
bpy.app.driver_namespace['__mixar_unlink_aliases']=retained
scene=bpy.context.scene
camera=bpy.data.objects.new('UnlinkCamera',bpy.data.cameras.new('UnlinkCamera'))
scene.collection.objects.link(camera);camera.location=(4,1,15)
camera.data.type='ORTHO';camera.data.ortho_scale=12;scene.camera=camera
scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=8
scene.cycles.use_denoising=False;scene.cycles.seed=0;scene.render.use_persistent_data=True
scene.render.resolution_x=480;scene.render.resolution_y=240;scene.render.resolution_percentage=100
scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='Standard'
scene.view_settings.look='None'
bpy.ops.ed.undo_push(message='Before native unlink')
''')
    def render(name):
        qa.eval(f'bpy.context.scene.render.filepath={str(tmp_path/(name+".png"))!r}\nbpy.ops.render.render(write_still=True)')
        return Image.open(tmp_path/(name+'.png')).convert('RGB').tobytes()
    warm=render('warm')
    program='''
import bpy
links=bpy.data.materials.get('UnlinkGui'+str(INDEX)).node_tree.links
edge=links[0]
links.remove(edge)
try: links.remove(edge)
except ReferenceError: pass
else: raise AssertionError('Retired link remained usable')
__result__=True
'''
    prefix="from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\n"
    scripts=[{'source':program.replace('INDEX',str(i))} for i in range(10)]
    handle=qa.eval(prefix+f'result=batch.submit({scripts!r},timeout_seconds=60)')
    status=f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({handle})"
    qa.wait(status+"['state'] in ('finished','failed')",timeout=60)
    receipt=qa.eval(prefix+f'result=batch.status({handle})')
    (tmp_path/'receipt.json').write_text(json.dumps(receipt,indent=2))
    assert receipt['state']=='finished' and receipt['receipt']['ok']
    qa.eval('''
retained=bpy.app.driver_namespace.pop('__mixar_unlink_aliases')
for aliases in retained:
    for alias in aliases:
        try: alias.is_valid
        except ReferenceError: pass
        else: raise AssertionError('Main link alias survived native retirement')
for i in range(10): assert len(bpy.data.materials['UnlinkGui'+str(i)].node_tree.links)==1
retained.clear()
''')
    native=render('native');assert native!=warm
    project=tmp_path/'native-unlink.blend'
    qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(project)!r})')
    qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True}}])
    qa.eval("assert all(len(bpy.data.materials['UnlinkGui'+str(i)].node_tree.links)==2 for i in range(10))")
    assert render('undo')==warm
    qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True,'shift':True}}])
    assert render('redo')==native
    qa.eval('''
for i in range(10):
    tree=bpy.data.materials['UnlinkGui'+str(i)].node_tree
    tree.links.new(tree.nodes['Source'].outputs[0],tree.nodes['Emission'].inputs['Color'])
''')
    assert render('reset')==warm
    qa.eval('''
for i in range(10):
    tree=bpy.data.materials['UnlinkGui'+str(i)].node_tree
    edge=next(link for link in tree.links if link.from_node.name=='Source')
    tree.links.remove(edge)
''')
    assert render('rna')==native
    qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(project)!r},load_ui=False,use_scripts=False)')
    assert render('reopened')==native
    (tmp_path/'verdict.json').write_text(json.dumps({'ok':True,'workers':10,'retained_main_aliases':30,
        'warm_render_updated':True,'native_matches_rna_pixels':True,'undo_redo':True,'reopened':True},indent=2))
