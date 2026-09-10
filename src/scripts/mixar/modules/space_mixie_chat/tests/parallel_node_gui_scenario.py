# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live parallel graph edits, retained-node rejection, undo and persistence."""
import importlib.util
import json
from pathlib import Path


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


live = load('_node_gui_live', 'parallel_gui_live_scenario.py')
fixture = load('_node_gui_source', 'test_parallel_node_app.py')
PROGRAM = fixture.PROGRAM.replace('rgb.outputs[0].default_value = color',
                                  'rgb.outputs[0].default_value = color\nmat.diffuse_color = color')
PROGRAM = PROGRAM.replace('for step in range(2000000):\n    checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff',
                          'while thread_time()-started < 6:\n    for step in range(10000):\n        checksum = (checksum+step*step) % 1000003')
PROGRAM = PROGRAM.replace('nodes.clear()', 'for initial_node in nodes:\n    nodes.remove(initial_node)')
PREFIX = live.PREFIX


def run(qa, out):
    out = Path(out).resolve()
    out.mkdir(exist_ok=False)
    verdict = {'ok': False, 'steps': qa.log}
    try:
        qa.step('prepare node GUI scene', qa.eval, live.SETUP + '''
for area in bpy.context.screen.areas:
    if area.type == 'VIEW_3D': area.spaces.active.shading.color_type = 'MATERIAL'
''')
        scripts = [{'source': PROGRAM.replace('INDEX', str(i)), 'filename': f'gui-node-{i}.py'} for i in range(10)]
        (out/'input.json').write_text(json.dumps({'scripts': scripts}, indent=2))
        handle = qa.step('submit ten node workers', qa.eval, PREFIX+f'result=batch.submit({scripts!r}, timeout_seconds=90)')
        status = f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch', fromlist=['status']).status({handle})"
        qa.wait("len(bpy.context.scene.objects)==11 or "+status+"['state'] in ('failed','finished')", timeout=40)
        initial = qa.eval(PREFIX+f'result=batch.status({handle})')
        (out/'initial.json').write_text(json.dumps(initial, indent=2))
        assert initial['state'] == 'running', initial
        qa.step('capture objects while node workers compute', qa.snap, str(out/'running.png'), area='VIEW_3D')
        qa.eval(PREFIX+f"assert batch.status({handle})['state']=='running'")
        qa.wait(status+"['state'] in ('finished','failed')", timeout=100)
        final = qa.eval(PREFIX+f'result=batch.status({handle})')
        (out/'receipt.json').write_text(json.dumps(final, indent=2))
        assert final['state'] == 'finished' and final['receipt']['ok'], final
        receipt = final['receipt']
        rows = receipt['tasks']
        assert len(rows) == len({r['native_thread_id'] for r in rows}) == 10
        ratio = sum(r['result']['cpu_seconds'] for r in rows)/receipt['worker_wall_seconds']
        assert ratio > 1.5, ratio
        check = '''
assert len(bpy.context.scene.objects)==11
assert tuple(bpy.data.objects['Preserved user object'].location)==(-2,0,0)
for i in range(10):
    tree=bpy.data.materials['NodeMaterial'+str(i)].node_tree
    assert len(tree.nodes)==5 and len(tree.links)==4
    assert tuple(tree.nodes['Color'].outputs[0].default_value)==((i+1)/16,(10-i)/16,0.25,1)
    assert tree.nodes['Emission'].inputs['Strength'].links[0].from_node==tree.nodes['Math']
'''
        qa.step('verify live graph state', qa.eval, check)
        qa.snap(str(out/'finished.png'), area='VIEW_3D')
        qa.cmd('sequence', steps=[{'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True}}])
        qa.eval("assert len(bpy.context.scene.objects)==1\nassert bpy.data.materials.get('NodeMaterial0') is None")
        qa.cmd('sequence', steps=[{'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True, 'shift': True}}])
        qa.eval(check)
        path = out/'live-node-scene.blend'
        qa.eval(f'bpy.ops.wm.save_as_mainfile(filepath={str(path)!r})')
        qa.eval(f'bpy.ops.wm.open_mainfile(filepath={str(path)!r}, use_scripts=False, load_ui=False)')
        qa.eval(check)
        qa.snap(str(out/'reopened.png'), area='VIEW_3D')
        stale_source = '''
import bpy
from time import thread_time
tree=bpy.data.materials.get('NodeMaterial0').node_tree
node=next(item for item in tree.nodes if item.name=='Color')
sockets=iter(node.outputs)
bpy.ops.mesh.primitive_cube_add()
started=thread_time()
while thread_time()-started<3:
    number=1
next(sockets).default_value=(1,0,0,1)
'''
        stale = qa.eval(PREFIX+f'result=batch.submit([{{"source": {stale_source!r}}}])')
        qa.wait('len(bpy.context.scene.objects)==12', timeout=20)
        qa.eval("tree=bpy.data.materials['NodeMaterial0'].node_tree\ntree.nodes.remove(tree.nodes['Color'])\nnew=tree.nodes.new('ShaderNodeRGB')\nnew.name='Color'\nnew.outputs[0].default_value=(0,1,0,1)")
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({stale})['state']=='finished'", timeout=20)
        rejected = qa.eval(PREFIX+f'result=batch.status({stale})')
        (out/'stale-node.json').write_text(json.dumps(rejected, indent=2))
        assert rejected['receipt']['tasks'][0]['error']['type'] == 'ReferenceError', rejected
        qa.eval("assert tuple(bpy.data.materials['NodeMaterial0'].node_tree.nodes['Color'].outputs[0].default_value)==(0,1,0,1)")
        # Grouping migrates the same node address into another tree. A lifetime
        # token alone would incorrectly retain authority through the old tree.
        moved_source = stale_source.replace('NodeMaterial0', 'NodeMaterial1')
        moved = qa.eval(PREFIX+f'result=batch.submit([{{"source": {moved_source!r}}}])')
        qa.wait('len(bpy.context.scene.objects)==13', timeout=20)
        qa.step('move a bound node into a group on Main', qa.eval, '''
mat=bpy.data.materials['NodeMaterial1']
tree=mat.node_tree
obj=next(o for o in bpy.context.scene.objects if o.type=='MESH' and len(o.data.materials) and o.data.materials[0]==mat)
bpy.context.view_layer.objects.active=obj
area=next(a for a in bpy.context.screen.areas if a.type=='VIEW_3D')
old_type=area.type
try:
    area.type='NODE_EDITOR'
    area.spaces.active.tree_type='ShaderNodeTree'
    area.spaces.active.shader_type='OBJECT'
    area.spaces.active.pin=True
    area.spaces.active.node_tree=tree
    for node in tree.nodes: node.select=False
    tree.nodes['Color'].select=True
    tree.nodes['Value'].select=True
    tree.nodes.active=tree.nodes['Color']
    with bpy.context.temp_override(area=area, region=next(r for r in area.regions if r.type=='WINDOW')):
        area.spaces.active.path.start(tree)
        assert area.spaces.active.edit_tree==tree, ('edit tree mismatch', area.spaces.active.edit_tree, tree)
        outcome=bpy.ops.node.group_make()
        assert outcome=={'FINISHED'}, ('group operation', outcome)
    assert tree.nodes.get('Color') is None, ('node not moved', [n.name for n in tree.nodes])
finally:
    area.type=old_type
''')
        qa.wait(f"__import__('mixar.modules.space_mixie_chat.core.parallel_gui_batch',fromlist=['status']).status({moved})['state']=='finished'", timeout=20)
        rejected_move = qa.eval(PREFIX+f'result=batch.status({moved})')
        (out/'moved-node.json').write_text(json.dumps(rejected_move, indent=2))
        assert rejected_move['receipt']['tasks'][0]['error']['type'] == 'ReferenceError', rejected_move
        qa.eval("group=next(n.node_tree for n in bpy.data.materials['NodeMaterial1'].node_tree.nodes if n.type=='GROUP')\nassert tuple(group.nodes['Color'].outputs[0].default_value)==(2/16,9/16,0.25,1)")
        verdict.update(ok=True, workers=10, cpu_over_wall=ratio, undo_redo=True,
                       reopened=True, stale_socket_rejected=True, moved_node_rejected=True, project=str(path),
                       snapshot_iteration=True,
                       visual_scope='Viewport display colors; separate Cycles test proves shader output')
        return verdict
    finally:
        (out/'verdict.json').write_text(json.dumps(verdict, indent=2))
