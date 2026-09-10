# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""QA scenario: inspect/edit a saved parallel batch in either GUI GIL mode.

This is an ABI and persistence prerequisite, NOT interactive parallel execution.
No backend chat or generation request is submitted. Requires the QA harness's
scenarios directory on sys.path and an owned, isolated authoring app.
"""
import json
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("_parallel_gui_runtime_probe", Path(__file__).with_name("parallel_gui_runtime_probe.py"))
_runtime = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_runtime)


PROGRAM = '''
import bpy
from mathutils import Matrix
bpy.ops.mesh.primitive_cube_add(size=1, location=(INDEX%5*2, INDEX//5*2, 0))
obj = bpy.context.active_object
obj.scale.z = 1+INDEX/8
obj.data.transform(Matrix.Translation((0, 0, 0.5)))
__result__ = {'name': obj.name, 'index': INDEX}
'''

STARTUP = '''
import sys, _bpy
assert not bpy.app.background and sys._is_gil_enabled() is expected_gil
assert _bpy._mixar_parallel_gui_no_gil is (not expected_gil)
assert 'bootstrap' in sys.modules
if expected_gil:
    try:
        _bpy._mixar_task_gui_control('submit', '{}')
    except RuntimeError as exc:
        assert 'opted-in Main' in str(exc)
    else:
        raise AssertionError('Default GIL-on GUI admitted a live batch')
assert hasattr(bpy.context.window_manager, 'mixar_qa_ui_dump')
called = []
try:
    _bpy._mixar_task_source_session(lambda: called.append(True))
except RuntimeError as exc:
    assert 'isolated source Main' in str(exc)
else:
    raise AssertionError('Normal GUI admitted an isolated source session')
assert not called
try:
    _bpy._mixar_task_jobs_probe(None)
except RuntimeError as exc:
    assert 'idle fixed diagnostic Main' in str(exc)
else:
    raise AssertionError('Normal GUI admitted native job fault probes')
try:
    _bpy._mixar_task_prefetch_probe()
except RuntimeError as exc:
    assert 'idle fixed diagnostic Main' in str(exc)
else:
    raise AssertionError('Normal GUI admitted native prefetch probes')
try:
    _bpy._mixar_task_frame_call(lambda: None)
except RuntimeError as exc:
    assert 'fixed diagnostic Main' in str(exc)
else:
    raise AssertionError('Normal GUI admitted frame callback probes')
try:
    _bpy._mixar_task_source_control('open')
except RuntimeError as exc:
    assert 'isolated source Main' in str(exc)
else:
    raise AssertionError('Normal GUI admitted an asynchronous source host')
try:
    _bpy._mixar_task_sources_run([], bpy.context.scene, 1)
except RuntimeError as exc:
    assert 'isolated source Main' in str(exc)
else:
    raise AssertionError('Normal GUI admitted an external batch')
result = {'python': sys.version, 'gil_enabled': sys._is_gil_enabled(),
          'bootstrap_loaded': True, 'source_admission_rejected': True,
          'windows': len(bpy.context.window_manager.windows)}
'''

PREPARE = '''
from mathutils import Quaternion
assert len(bpy.context.scene.objects) == 10
for i, name in enumerate(names):
    obj = bpy.data.objects[name]
    assert tuple(obj.location) == (i%5*2, i//5*2, 0)
    assert tuple(obj.scale) == (1, 1, 1+i/8)
    assert len(obj.data.vertices) == 8 and len(obj.data.polygons) == 6
    assert set(v.co.z for v in obj.data.vertices) == {0, 1}
    mat = bpy.data.materials.new('GUI ABI '+str(i))
    mat.diffuse_color = (0.08, 0.55, 0.75, 1) if i < 5 else (0.85, 0.35, 0.08, 1)
    obj.data.materials.append(mat)
    obj.select_set(i == 4)
bpy.context.view_layer.objects.active = bpy.data.objects[names[4]]
for area in bpy.context.screen.areas:
    if area.type == 'VIEW_3D':
        space = area.spaces.active
        space.shading.type = 'SOLID'
        space.shading.color_type = 'MATERIAL'
        space.overlay.show_floor = False
        space.overlay.show_axis_x = False
        space.overlay.show_axis_y = False
        space.region_3d.view_rotation = Quaternion((0.88, 0.34, 0.12, 0.29)).normalized()
        space.region_3d.view_location = (4, 1, 1)
        space.region_3d.view_distance = 14
bpy.context.view_layer.update()
bpy.ops.ed.undo_push(message='Parallel GUI serial baseline')
result = {'objects': 10, 'vertices_verified': 80, 'active': names[4]}
'''


def run(qa, source, out, expected_gil=True):
    source, out = Path(source).resolve(), Path(out).resolve()
    out.mkdir(exist_ok=False)
    receipt = json.loads((source/'result.json').read_text())
    assert receipt['gil_enabled'] is False and receipt['mesh_objects'] == 10
    assert len(receipt['tasks']) == 10
    assert all(row['status'] == 'success' for row in receipt['tasks'])
    assert len({row['native_thread_id'] for row in receipt['tasks']}) == 10
    names = [row['result']['name'] for row in receipt['tasks']]
    assert [row['result']['index'] for row in receipt['tasks']] == list(range(10))
    verdict = {'scope': ('normal_gil_on_gui' if expected_gil else 'opt_in_nogil_gui')+'_abi_and_saved_parallel_scene', 'ok': False,
               'interactive_parallel_execution': False, 'steps': qa.log}
    try:
        startup = qa.step('verify normal startup and admission boundary', qa.eval, f'expected_gil = {expected_gil!r}\n'+STARTUP)
        if not expected_gil:
            verdict['foreign_access'] = qa.step('reject unmanaged foreign RNA and timers', qa.eval, _runtime.FOREIGN)
            qa.step('queue background UI results without bpy access', qa.eval, _runtime.FORWARDED)
            qa.wait("bpy.context.window_manager.get('_parallel_main_callback_proof') == 10", timeout=5)
            qa.eval("del bpy.context.window_manager['_parallel_main_callback_proof']")
            verdict['main_callbacks_delivered'] = 10
        caps = qa.cmd('capabilities')
        assert caps['authoring'] and caps['input_mode'] == 'simulation'
        # Exercise deferred Python UI registration through the native menu path.
        qa.step('open File menu semantically', qa.click, text='File', but_type='Pulldown')
        menu = qa.cmd('dump', popup=True)
        assert any(w.get('op') == 'WM_OT_save_as_mainfile' for w in menu['widgets'])
        qa.step('dismiss menu with native Escape', qa.press, 'ESC')
        blend = source/'parallel-scripts.blend'
        qa.step('load completed parallel scene', qa.eval,
                f"bpy.ops.wm.open_mainfile(filepath={str(blend)!r}, use_scripts=False, load_ui=False)")
        verdict['handlers'] = qa.step('verify handler snapshots and file-load reset under concurrent mutation', qa.eval,
            f'source_blend = {str(blend)!r}\n'+_runtime.HANDLERS)
        prepared = qa.step('verify geometry and frame all ten objects', qa.eval,
                           f'names = {names!r}\n'+PREPARE)
        qa.step('capture before native edit', qa.snap, str(out/'before.png'), area='VIEW_3D')
        def check(z):
            return qa.eval(f'''
names = {names!r}
assert len(bpy.context.scene.objects) == 10
for i, name in enumerate(names):
    obj = bpy.data.objects[name]
    assert tuple(obj.location) == (i%5*2, i//5*2, {z} if i == 4 else 0)
    assert tuple(obj.scale) == (1, 1, 1+i/8)
    assert len(obj.data.vertices) == 8 and len(obj.data.polygons) == 6
    assert set(v.co.z for v in obj.data.vertices) == {{0, 1}}
    assert len(obj.data.materials) == 1
assert bpy.context.view_layer.objects.active.name == names[4]
assert [obj.name for obj in bpy.context.selected_objects] == [names[4]]
result = {{'objects': 10, 'selected_z': {z}, 'coordinates_verified': 80}}
''')
        sequence = [{'focus_area': 'VIEW_3D'}, {'press': {'key': 'G'}},
                    {'press': {'key': 'Z'}}, {'type': '2'}, {'press': {'key': 'RET'}}]
        moved = qa.step('move selected object using native keys', qa.cmd, 'sequence',
                        steps=sequence, expect={'mode': 'OBJECT', 'active_object': names[4]})
        assert moved['ok'], moved
        qa.step('verify only selected object moved', check, 2)
        qa.step('capture native edit', qa.snap, str(out/'moved.png'), area='VIEW_3D')
        qa.step('undo through native keymap', qa.cmd, 'sequence', steps=[
            {'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True}}])
        qa.step('verify undo restored geometry and selection', check, 0)
        qa.step('redo through native keymap', qa.cmd, 'sequence', steps=[
            {'focus_area': 'VIEW_3D'}, {'press': {'key': 'Z', 'ctrl': True, 'shift': True}}])
        qa.step('verify redo restored native edit', check, 2)
        saved = out/'edited-parallel-scene.blend'
        qa.step('save edited scene', qa.eval,
                f"bpy.ops.wm.save_as_mainfile(filepath={str(saved)!r})")
        qa.step('reopen edited scene', qa.eval,
                f"bpy.ops.wm.open_mainfile(filepath={str(saved)!r}, use_scripts=False, load_ui=False)")
        final = qa.step('verify persisted edit and all ten meshes', check, 2)
        qa.step('capture reopened result', qa.snap, str(out/'reopened.png'), area='VIEW_3D')
        assert qa.eval('import sys; result = sys._is_gil_enabled()') is expected_gil
        verdict.update(ok=True, startup=startup, prepared=prepared, final=final,
                       names=names, project=str(saved), visual_review_required=True)
        return verdict
    except Exception as exc:
        verdict['error'] = str(exc)
        raise
    finally:
        (out/'verdict.json').write_text(json.dumps(verdict, indent=2)+'\n')
