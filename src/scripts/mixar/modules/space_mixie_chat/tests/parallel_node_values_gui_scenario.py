# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native value writes must update an already evaluated and rendered graph."""
import json
from pathlib import Path
from PIL import Image

PREFIX = 'from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\n'
PROGRAM = '''
import bpy
from time import thread_time
index = INDEX
nodes = bpy.data.materials.get('WarmMaterial'+str(index)).node_tree.nodes
color = nodes['Color'].outputs[0]
strength = nodes['Value'].outputs[0]
for step in range(500):
    color.default_value = ((index+1)/16, (10-index)/16, 0.25, 1)
    strength.default_value = 2
started = thread_time()
while thread_time()-started < 6:
    checksum = 0
    for step in range(10000):
        checksum = (checksum+step*step) % 1000003
__result__ = {'cpu_seconds': thread_time()-started}
'''


def run(qa, out, *, inputs=False):
    out = Path(out).resolve()
    out.mkdir(exist_ok=False)
    verdict = {'ok': False, 'steps': qa.log}
    def shader(code):
        if inputs:
            code = code.replace("nodes['Color'].outputs[0]", "nodes['Emission'].inputs['Color']")
            code = code.replace("nodes['Value'].outputs[0]", "nodes['Emission'].inputs['Strength']")
        return code
    try:
        qa.step('prepare warm shader scene', qa.eval, '''
import sys
assert not sys._is_gil_enabled()
for obj in list(bpy.data.objects): bpy.data.objects.remove(obj, do_unlink=True)
for index in range(10):
    mat=bpy.data.materials.new('WarmMaterial'+str(index))
    tree=mat.node_tree
    tree.nodes.clear()
    color=tree.nodes.new('ShaderNodeRGB')
    color.name='Color'
    color.outputs[0].default_value=(0.125,0.125,0.125,1)
    value=tree.nodes.new('ShaderNodeValue')
    value.name='Value'
    value.outputs[0].default_value=1
    emission=tree.nodes.new('ShaderNodeEmission')
    emission.name='Emission'
    output=tree.nodes.new('ShaderNodeOutputMaterial')
    output.name='Output'
    tree.links.new(color.outputs[0], emission.inputs['Color'])
    tree.links.new(value.outputs[0], emission.inputs['Strength'])
    tree.links.new(emission.outputs[0], output.inputs['Surface'])
    bpy.ops.mesh.primitive_cube_add(size=1, location=(index%5*2,index//5*2,0))
    bpy.context.object.data.materials.append(mat)
scene=bpy.context.scene
camera=bpy.data.objects.new('WarmCamera', bpy.data.cameras.new('WarmCamera'))
scene.collection.objects.link(camera)
camera.location=(4,1,15)
camera.data.type='ORTHO'
camera.data.ortho_scale=12
scene.camera=camera
scene.render.engine='CYCLES'
scene.cycles.device='CPU'
scene.cycles.samples=8
scene.cycles.use_denoising=False
scene.cycles.seed=0
scene.render.use_persistent_data=True
scene.render.resolution_x,scene.render.resolution_y=480,240
scene.render.resolution_percentage=100
scene.view_settings.view_transform='Standard'
scene.view_settings.look='None'
scene.render.image_settings.file_format='PNG'
bpy.context.view_layer.update()
bpy.ops.ed.undo_push(message='Before native socket values')
''')
        if inputs:
            qa.step('prepare direct shader input values', qa.eval, '''
for mat in bpy.data.materials:
    if not mat.name.startswith('WarmMaterial'): continue
    tree=mat.node_tree
    tree.links.clear()
    emission=tree.nodes['Emission']
    emission.inputs['Color'].default_value=(0.125,0.125,0.125,1)
    emission.inputs['Strength'].default_value=1
    tree.links.new(emission.outputs[0],tree.nodes['Output'].inputs['Surface'])
bpy.context.view_layer.update()
bpy.ops.ed.undo_push(message='Before native socket input values')
''')
        def render(name):
            qa.step('render '+name, qa.eval,
                    f"bpy.context.scene.render.filepath={str(out/(name+'.png'))!r}\nbpy.ops.render.render(write_still=True)")
        render('warm')
        scripts = [{'source': shader(PROGRAM).replace('INDEX', str(i))} for i in range(10)]
        handle = qa.eval(PREFIX+f'result=batch.submit({scripts!r}, timeout_seconds=90)')
        status = f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({handle})"
        qa.wait(shader("all(m.node_tree.nodes['Value'].outputs[0].default_value==2 for m in bpy.data.materials if m.name.startswith('WarmMaterial'))"), timeout=30)
        qa.eval(PREFIX+f"assert batch.status({handle})['state']=='running'")
        check = shader('''
bpy.context.view_layer.update()
graph=bpy.context.evaluated_depsgraph_get()
for index in range(10):
    material=bpy.data.materials['WarmMaterial'+str(index)]
    for mat in (material,material.evaluated_get(graph)):
        assert tuple(mat.node_tree.nodes['Color'].outputs[0].default_value)==((index+1)/16,(10-index)/16,0.25,1)
        assert mat.node_tree.nodes['Value'].outputs[0].default_value==2
''')
        qa.step('check evaluated shader values while workers run', qa.eval, check)
        qa.wait(status+"['state'] in ('finished','failed')", timeout=100)
        final = qa.eval(PREFIX+f'result=batch.status({handle})')
        (out/'receipt.json').write_text(json.dumps(final, indent=2))
        assert final['state']=='finished' and final['receipt']['ok'], final
        receipt=final['receipt']
        assert len({row['native_thread_id'] for row in receipt['tasks']})==10
        assert receipt['main_dispatch_executed'] <= 120
        render('native')
        qa.cmd('sequence', steps=[{'focus_area':'VIEW_3D'}, {'press':{'key':'Z','ctrl':True}}])
        qa.eval(shader("assert all(m.node_tree.nodes['Value'].outputs[0].default_value==1 for m in bpy.data.materials if m.name.startswith('WarmMaterial'))"))
        qa.cmd('sequence', steps=[{'focus_area':'VIEW_3D'}, {'press':{'key':'Z','ctrl':True,'shift':True}}])
        qa.eval(check)
        project=out/'native-socket-values.blend'
        qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(project)!r})')
        qa.eval(shader("for m in bpy.data.materials:\n    if m.name.startswith('WarmMaterial'):\n        m.node_tree.nodes['Color'].outputs[0].default_value=(0.125,0.125,0.125,1)\n        m.node_tree.nodes['Value'].outputs[0].default_value=1"))
        render('reset')
        qa.eval(shader("for i in range(10):\n    nodes=bpy.data.materials['WarmMaterial'+str(i)].node_tree.nodes\n    nodes['Color'].outputs[0].default_value=((i+1)/16,(10-i)/16,0.25,1)\n    nodes['Value'].outputs[0].default_value=2"))
        render('rna')
        images={name:Image.open(out/(name+'.png')).convert('RGB') for name in ('warm','native','reset','rna')}
        assert images['native'].tobytes()==images['rna'].tobytes()
        assert images['warm'].tobytes()==images['reset'].tobytes()
        assert images['native'].tobytes()!=images['warm'].tobytes()
        qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(project)!r}, load_ui=False, use_scripts=False)')
        qa.eval(check)
        render('reopened')
        assert Image.open(out/'reopened.png').convert('RGB').tobytes()==images['native'].tobytes()
        verdict.update(ok=True, workers=10, surface='inputs' if inputs else 'outputs', evaluated_values_during_work=True,
                       native_matches_rna_pixels=True, reset_matches_warm_pixels=True,
                       undo_redo=True, reopened=True, project=str(project))
    finally:
        (out/'verdict.json').write_text(json.dumps(verdict, indent=2))
