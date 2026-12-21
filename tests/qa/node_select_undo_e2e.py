# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Node-editor selection without undo steps, and the redo guard: no backend, no credits.

Node-editor undo is memfile undo, whose every step serializes every ID in the file; on a
CAD car (29k objects) each took ~350 ms, and a press-and-drag ran `NODE_OT_select` (with
its own step) before the drag started, so the node trailed the cursor. The overlays drop
`OPTYPE_UNDO` from the node selection operators (`space_node/node_select.cc`) and refuse
Adjust Last Operation for a step pushed after such a selection (`undo/ed_undo.cc`): that
redo loads the step before the selection and would re-run the operator on the old one.

Driven with real mouse and key events (operators called from `qa.eval` run inside the
harness's own operator, which suppresses undo pushes and registration). A material with
nodes A and B is shown in a Shader Editor; A is selected and saved in a baseline step.
Expected on the fixed build:
- drag B while A is selected: B moves, A stays; B ends selected; the undo history gains
  exactly one step (the move, no 'Select'); Adjust Last Operation is refused;
- control: dragging the already selected B again adds one step and keeps Adjust Last
  Operation available;
- box select on empty canvas deselects and pushes no step;
- Ctrl+Z: back to the first move (B selected); Ctrl+Z again: B back where it was AND A
  selected again (the baseline); Ctrl+Shift+Z twice brings both moves back, B selected;
- the same app process answers throughout.

Replay: QA_HARNESS=../mixar-qa-harness MIXAR_QA_PORT=<port>
QA_SCENARIO_OUT=<dir> py -3 tests/qa/node_select_undo_e2e.py
"""
import json
import os
from pathlib import Path
import sys

_HARNESS = os.environ.get('QA_HARNESS') or str(Path(__file__).resolve().parents[3] / 'mixar-qa-harness')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios'))
from lib import ScenarioFail, run_scenario  # noqa: E402

SCENARIO = 'node_select_undo'
MAT = 'QA_NodeSelectUndo'
DRAG_PX = 160

# Shared helpers, prefixed to every eval.
PRELUDE = f'''
import json, os
MAT = {MAT!r}
def _area():
    ptr = bpy.app.driver_namespace.get('qa_nsu', {{}}).get('area')
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.as_pointer() == ptr:
                return win, area
    return None, None
def _region():
    win, area = _area()
    return next(r for r in area.regions if r.type == 'WINDOW')
def _override():
    win, area = _area()
    return bpy.context.temp_override(window=win, area=area, region=_region(), screen=win.screen)
def _nodes():
    tree = bpy.data.materials[MAT].node_tree
    return tree.nodes['A'], tree.nodes['B']
def _win_xy(node, dx=30, dy=-10):
    region = _region()
    scale = bpy.context.preferences.system.ui_scale
    x, y = region.view2d.view_to_region((node.location.x + dx) * scale,
                                        (node.location.y + dy) * scale, clip=False)
    return region.x + x, region.y + y
def _steps():
    hist = json.loads(bpy.context.window_manager.mixar_undo_history or '{{}}')
    return [s['name'] for s in sorted(hist.get('steps', []), key=lambda s: s['index'])]
def _state():
    a, b = _nodes()
    with _override():
        can_adjust = bpy.ops.ed.undo_redo.poll()
    return {{'a_sel': a.select, 'b_sel': b.select, 'a_x': round(a.location.x, 1),
             'b_x': round(b.location.x, 1), 'pid': os.getpid(), 'steps': _steps(),
             'can_adjust': can_adjust}}
'''

SETUP = '''
assert os.environ.get('MIXAR_QA') == '1'
win = bpy.context.window_manager.windows[0]
area = max(win.screen.areas, key=lambda a: a.width * a.height)
bpy.app.driver_namespace['qa_nsu'] = {'area': area.as_pointer(), 'prev': area.ui_type}
mat = bpy.data.materials.get(MAT) or bpy.data.materials.new(MAT)
mat.use_nodes = True
tree = mat.node_tree
tree.nodes.clear()
a = tree.nodes.new('ShaderNodeRGB'); a.name = 'A'; a.location = (0.0, 0.0)
b = tree.nodes.new('ShaderNodeRGB'); b.name = 'B'; b.location = (400.0, 0.0)
ob = bpy.context.view_layer.objects.active
if ob is None or ob.type != 'MESH':
    bpy.ops.mesh.primitive_cube_add()
    ob = bpy.context.view_layer.objects.active
ob.active_material = mat
area.ui_type = 'ShaderNodeTree'
area.spaces.active.node_tree = tree
area.spaces.active.pin = True
area.spaces.active.show_region_ui = False
area.spaces.active.show_region_toolbar = False
area.tag_redraw()
result = {'area': area.ui_type}
'''

FRAME = '''
view = bpy.context.preferences.view
smooth, view.smooth_view = view.smooth_view, 0  # frame at once: coordinates are read next
with _override():
    bpy.ops.node.view_all()
view.smooth_view = smooth
result = {'b_w': _nodes()[1].dimensions.x}
'''

BASELINE = '''
a, b = _nodes()
a.select, b.select = True, False
bpy.data.materials[MAT].node_tree.nodes.active = a
bpy.ops.ed.undo_push(message='QA baseline')
region = _region()
result = dict(_state(), b_xy=_win_xy(b), empty_xy=(region.x + 60, region.y + 60))
'''

STATE = 'result = _state()'

TEARDOWN = '''
win, area = _area()
if area is not None:
    area.spaces.active.pin = False
    area.ui_type = bpy.app.driver_namespace['qa_nsu']['prev']
bpy.app.driver_namespace.pop('qa_nsu', None)
mat = bpy.data.materials.get(MAT)
if mat is not None:
    for ob in bpy.data.objects:
        for slot in ob.material_slots:
            if slot.material == mat:
                slot.material = None
    bpy.data.materials.remove(mat)
result = {'pid': os.getpid()}
'''


def _write_evidence(evidence):
    out = os.environ.get('QA_SCENARIO_OUT')
    if not out:
        return
    path = Path(out)
    path.mkdir(parents=True, exist_ok=True)
    (path / f'{SCENARIO}.json').write_text(json.dumps(evidence, indent=2, default=str) + '\n')


def _eval(qa, name, code, evidence):
    got = qa.step(name, qa.eval, PRELUDE + code)
    evidence['steps'][name] = got
    return got


def _expect(mismatches, name, got, want):
    diff = {k: (got.get(k), v) for k, v in want.items() if got.get(k) != v}
    if diff:
        mismatches.append(f'{name}: {diff}')


def _node_x(name):
    return f"round(bpy.data.materials[{MAT!r}].node_tree.nodes[{name!r}].location.x, 1)"


def _run(qa, evidence):
    qa.step('dismiss_splash', qa.dismiss_splash)
    _eval(qa, 'setup', SETUP, evidence)
    qa.wait(f"bpy.data.materials[{MAT!r}].node_tree.nodes['B'].dimensions.x > 0", timeout=20)
    _eval(qa, 'frame', FRAME, evidence)
    qa.wait('True', timeout=5)
    m = []
    base = _eval(qa, 'baseline', BASELINE, evidence)
    pid, a_x, b_x, steps0 = base['pid'], base['a_x'], base['b_x'], base['steps']
    (bx, by) = base['b_xy']

    # 1. Press on the unselected B and drag it: select + move in one gesture.
    qa.step('drag_b', qa.cmd, 'drag', **{'from': {'x': bx, 'y': by}, 'to': {'x': bx + DRAG_PX, 'y': by}})
    qa.wait(f"{_node_x('B')} != {b_x}", timeout=10)
    moved = _eval(qa, 'after_drag', STATE, evidence)
    _expect(m, 'after_drag', moved, {'a_x': a_x, 'a_sel': False, 'b_sel': True,
                                     'can_adjust': False, 'pid': pid})
    new_steps = moved['steps'][len(steps0):]
    if moved['steps'][:len(steps0)] != steps0 or len(new_steps) != 1 or 'Select' in new_steps[0]:
        m.append(f'after_drag steps: {moved["steps"]} (want baseline + one move step)')
    if moved['b_x'] <= b_x:
        m.append(f'after_drag: B did not move right ({moved["b_x"]} vs {b_x})')
    b_moved = moved['b_x']

    # 2. Control: drag the already selected B again. Its selection is in the last step, so
    #    Adjust Last Operation stays available.
    bx2, by2 = _eval(qa, 'b_xy_again', 'result = _win_xy(_nodes()[1])', evidence)
    qa.step('drag_b_again', qa.cmd, 'drag',
            **{'from': {'x': bx2, 'y': by2}, 'to': {'x': bx2 + DRAG_PX, 'y': by2}})
    qa.wait(f"{_node_x('B')} != {b_moved}", timeout=10)
    control = _eval(qa, 'control', STATE, evidence)
    _expect(m, 'control', control, {'a_x': a_x, 'b_sel': True, 'can_adjust': True})
    if len(control['steps']) != len(moved['steps']) + 1:
        m.append(f'control steps: {control["steps"]} (want one more move step)')
    b_moved2 = control['b_x']

    # 3. Box select on empty canvas (deselects all): no step.
    ex, ey = base['empty_xy']
    qa.step('box_select', qa.cmd, 'drag',
            **{'from': {'x': ex, 'y': ey}, 'to': {'x': ex + 40, 'y': ey + 40}})
    qa.wait(f"not bpy.data.materials[{MAT!r}].node_tree.nodes['B'].select", timeout=10)
    boxed = _eval(qa, 'after_box_select', STATE, evidence)
    if boxed['steps'] != control['steps']:
        m.append(f'box select pushed a step: {boxed["steps"]} vs {control["steps"]}')

    # Key presses last: the harness's simulated modifiers can stay down for later drags.
    # 4. Ctrl+Z: back to the first move's step; the unsaved box deselection goes with it.
    qa.step('ctrl_z', qa.cmd, 'press', key='Z', ctrl=True)
    qa.wait(f"{_node_x('B')} == {b_moved}", timeout=10)
    undone1 = _eval(qa, 'after_undo_1', STATE, evidence)
    _expect(m, 'after_undo_1', undone1, {'b_x': b_moved, 'a_x': a_x, 'a_sel': False, 'b_sel': True})

    # 5. Ctrl+Z again: the first move and the click's selection go back together.
    qa.step('ctrl_z_2', qa.cmd, 'press', key='Z', ctrl=True)
    qa.wait(f"{_node_x('B')} == {b_x}", timeout=10)
    undone2 = _eval(qa, 'after_undo_2', STATE, evidence)
    _expect(m, 'after_undo_2', undone2, {'b_x': b_x, 'a_x': a_x, 'a_sel': True, 'b_sel': False})

    # 6. Ctrl+Shift+Z twice: both moves, with B selected, come back.
    qa.step('ctrl_shift_z', qa.cmd, 'press', key='Z', ctrl=True, shift=True)
    qa.wait(f"{_node_x('B')} == {b_moved}", timeout=10)
    redone1 = _eval(qa, 'after_redo_1', STATE, evidence)
    _expect(m, 'after_redo_1', redone1, {'b_x': b_moved, 'a_x': a_x, 'a_sel': False, 'b_sel': True})
    qa.step('ctrl_shift_z_2', qa.cmd, 'press', key='Z', ctrl=True, shift=True)
    qa.wait(f"{_node_x('B')} == {b_moved2}", timeout=10)
    redone2 = _eval(qa, 'after_redo_2', STATE, evidence)
    _expect(m, 'after_redo_2', redone2, {'b_x': b_moved2, 'a_x': a_x, 'b_sel': True})

    after = _eval(qa, 'teardown', TEARDOWN, evidence)
    if after['pid'] != pid:
        raise ScenarioFail(f'app restarted: pid {pid} -> {after["pid"]}')
    if m:
        raise ScenarioFail('node select undo (got, want): ' + '; '.join(m))
    return {'pid': pid, 'steps': evidence['steps']}


def run(qa):
    evidence = {'scenario': SCENARIO, 'ok': False, 'steps': {}}
    try:
        verdict = _run(qa, evidence)
        evidence['ok'] = True
        return verdict
    except Exception as exc:
        evidence['failure'] = str(exc)
        raise
    finally:
        _write_evidence(evidence)


if __name__ == '__main__':
    run_scenario(SCENARIO, run)
