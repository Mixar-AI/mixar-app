# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Visible live material edits, undo/reopen and deleted-binding rejection."""
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location('_material_live_fixture', Path(__file__).with_name('parallel_gui_live_scenario.py'))
live = importlib.util.module_from_spec(spec); spec.loader.exec_module(live)
PREFIX = 'from mixar.modules.space_mixie_chat.core import parallel_gui_batch as batch\n'
PROGRAM = '''
import bpy
from time import thread_time
index = INDEX
mat = bpy.data.materials.new('LiveMaterial'+str(index))
mat.diffuse_color = ((index+1)/32, (10-index)/32, 0.125, 1)
mat.roughness = (index+1)/16
mat.metallic = index/16
bpy.ops.mesh.primitive_cube_add(size=1, location=(index%5*2, index//5*2, 0))
obj = bpy.context.active_object
obj.data.materials.append(mat)
obj.scale.z = 1+index/8
started = thread_time()
checksum = 0
while thread_time()-started < 5:
    for step in range(10000):
        checksum = (checksum+step*step) % 1000003
cpu = thread_time()-started
mat.diffuse_color = ((index+1)/16, (10-index)/16, 0.25, 1)
obj.location.z = 1
__result__ = {'object': obj, 'material': mat, 'cpu_seconds': cpu}
'''


def run(qa, out):
    out = Path(out).resolve(); out.mkdir(exist_ok=False)
    verdict = {'ok':False, 'steps':qa.log}
    try:
        qa.step('prepare material viewport', qa.eval, live.SETUP+'''
for area in bpy.context.screen.areas:
    if area.type == 'VIEW_3D': area.spaces.active.shading.color_type = 'MATERIAL'
''')
        scripts = [{'source':PROGRAM.replace('INDEX',str(i)), 'filename':f'live-material-{i}.py'} for i in range(10)]
        (out/'input.json').write_text(json.dumps({'scripts':scripts},indent=2)+'\n')
        handle = qa.step('submit ten material workers', qa.eval, PREFIX+f'result = batch.submit({scripts!r}, timeout_seconds=90)')
        status = f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({handle})"
        qa.wait("len([o for o in bpy.context.scene.objects if o.type == 'MESH' and len(o.data.materials) == 1]) == 10 or "+status+"['state'] in ('failed','finished')",timeout=35)
        initial = qa.eval(PREFIX+f'result=batch.status({handle})')
        (out/'initial-status.json').write_text(json.dumps(initial,indent=2)+'\n')
        assert initial['state'] == 'running', initial
        qa.step('capture materials while workers compute', qa.snap, str(out/'running.png'), area='VIEW_3D')
        qa.eval(PREFIX+f"assert batch.status({handle})['state'] == 'running'")
        qa.wait(status+"['state'] in ('finished','failed')",timeout=100)
        completed = qa.eval(PREFIX+f'result=batch.status({handle})')
        (out/'receipt.json').write_text(json.dumps(completed,indent=2)+'\n')
        receipt = completed['receipt']
        assert completed['state'] == 'finished' and receipt['ok'], completed
        rows = receipt['tasks']; assert len(rows) == len({r['native_thread_id'] for r in rows}) == 10
        ratio = sum(r['result']['cpu_seconds'] for r in rows)/receipt['worker_wall_seconds']
        assert ratio > 1.5
        names = [r['result']['object']['name'] for r in rows]
        check = f'''
assert len(bpy.context.scene.objects) == 11
assert tuple(bpy.data.objects['Preserved user object'].location) == (-2,0,0)
for i,name in enumerate({names!r}):
    obj = bpy.data.objects[name]
    mat = bpy.data.materials['LiveMaterial'+str(i)]
    assert len(obj.data.materials) == 1 and obj.data.materials[0] == mat
    assert tuple(mat.diffuse_color) == ((i+1)/16,(10-i)/16,0.25,1)
    assert mat.roughness == (i+1)/16 and mat.metallic == i/16
    assert tuple(obj.location) == (i%5*2,i//5*2,1)
'''
        qa.eval(check)
        # Original RNA values can be correct while Workbench still sees an old
        # evaluated Material. Read the same evaluated IDs the draw engine uses.
        evaluated_check = f'''
depsgraph = bpy.context.evaluated_depsgraph_get()
for i,name in enumerate({names!r}):
    evaluated = bpy.data.objects[name].evaluated_get(depsgraph)
    material = evaluated.data.materials[0]
    assert tuple(material.diffuse_color) == ((i+1)/16,(10-i)/16,0.25,1), (i,tuple(material.diffuse_color))
    assert material.roughness == (i+1)/16 and material.metallic == i/16
'''
        qa.step('verify evaluated material colors before capture', qa.eval, evaluated_check)
        qa.step('capture completed material colors', qa.snap, str(out/'finished.png'), area='VIEW_3D')
        qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True}}])
        qa.eval("assert len(bpy.context.scene.objects) == 1\nassert not any(m.name.startswith('LiveMaterial') for m in bpy.data.materials)")
        qa.cmd('sequence',steps=[{'focus_area':'VIEW_3D'},{'press':{'key':'Z','ctrl':True,'shift':True}}])
        qa.eval(check)
        path=out/'live-material-scene.blend'
        qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(path)!r})')
        qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(path)!r},use_scripts=False,load_ui=False)')
        qa.eval(check)
        qa.eval(evaluated_check)
        qa.step('capture reopened materials', qa.snap,str(out/'reopened.png'),area='VIEW_3D')

        qa.step('reject unmanaged material properties and cached methods', qa.eval, '''
import threading
mat = bpy.data.materials['LiveMaterial0']
get_material = bpy.data.materials.get
new_material = bpy.data.materials.new
failures = []
def worker():
    for callback in (lambda: mat.roughness, lambda: get_material('LiveMaterial0'), lambda: new_material('MustNotCreate')):
        try: callback()
        except RuntimeError: failures.append(True)
thread=threading.Thread(target=worker);thread.start();thread.join(5)
assert not thread.is_alive() and len(failures)==3
assert bpy.data.materials.get('MustNotCreate') is None
''')
        qa.eval("mat=bpy.data.materials.new('DeletionTarget')\nmat.roughness=0.125")
        deletion_source = '''
import bpy
from time import thread_time
mat=bpy.data.materials.get('DeletionTarget')
bpy.ops.mesh.primitive_cube_add()
started=thread_time()
while thread_time()-started<3:
    value=1
mat.roughness=0.25
'''
        deleted = qa.eval(PREFIX+f"result=batch.submit([{{'source':{deletion_source!r}}}])")
        qa.wait('len(bpy.context.scene.objects)==12',timeout=15)
        qa.step('delete and replace a worker-bound material',qa.eval,"bpy.data.materials.remove(bpy.data.materials['DeletionTarget'],do_unlink=True)\nreplacement=bpy.data.materials.new('DeletionTarget')\nreplacement.roughness=0.875")
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({deleted})['state']=='finished'",timeout=15)
        stale=qa.eval(PREFIX+f'result=batch.status({deleted})')
        (out/'deleted-binding.json').write_text(json.dumps(stale,indent=2)+'\n')
        assert stale['receipt']['tasks'][0]['error']['type']=='ReferenceError',stale
        qa.eval("assert bpy.data.materials['DeletionTarget'].roughness==0.875")
        verdict.update(ok=True,workers=10,cpu_over_wall=ratio,undo_redo=True,reopened=True,
                       stale_material_rejected=True,unmanaged_rejected=3,project=str(path))
        return verdict
    except Exception as exc:
        verdict['error']=str(exc);raise
    finally:
        (out/'verdict.json').write_text(json.dumps(verdict,indent=2)+'\n')
