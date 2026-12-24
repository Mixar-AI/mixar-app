# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stale node and socket wrappers after node removal: no backend, no credits.

Replays mixar-backend#2232 (Windows 4.5.5 crash, ``bad_access`` writing address
0 in ``NodeSocketColor_default_value_set`` <- ``RNA_property_float_set_array``
<- ``py_to_array``). The agent script looked up a Principled BSDF, then removed
"every other" Principled node with ``nd is not bsdf``. Node wrappers are
created per access, so ``is`` never matched and the loop removed ``bsdf``
itself through another wrapper; ``Nodes.remove()`` only invalidates the wrapper
it is given, so the next ``bsdf.inputs['Base Color'].default_value = ...`` wrote
through freed memory. The ``node.cc`` / ``bpy_rna.cc`` overlays (``MIXAR-2232``)
invalidate every wrapper of a freed node or socket, so the access raises
ReferenceError.

Every case is sent with ``qa.eval`` (direct exec; the agent executor is not
what is under test), builds its own uniquely named material, and removes it
afterwards by name through ``bpy.data``. A case that raises anything other than
the expected ReferenceError records the exception's type and counts as a
mismatch, so the remaining cases still replay on the unfixed build.

Expected on the fixed build:
- valid: a live socket still takes and returns the color, removing a DIFFERENT
  node leaves every wrapper of this one working, and the script fixed to
  compare with ``!=`` keeps the linked node and sets the color;
- agent_script: the crashing script's shape raises ReferenceError at the color
  write;
- kept_inputs / kept_socket / kept_color_array: the ``node.inputs``
  collection, a socket or its ``default_value`` array kept across
  ``nodes.remove(node)`` raises ReferenceError on the next read or write;
- nodes_clear: a node and a socket kept across ``nodes.clear()`` raise;
- material_removed: a node and a socket kept across
  ``bpy.data.materials.remove(mat)`` raise;
- the same app process (pid) answers before and after every case.

Measured on unfixed macOS (vanilla Blender 5.2, same code path): valid passes;
agent_script and kept_inputs raise KeyError (the freed node's socket list reads
empty); kept_socket crashes in ``RNA_property_float_set_array`` <-
``py_to_array`` (the report's frames), and kept_color_array, nodes_clear and
material_removed crash too, so the scenario fails on the pid check.

Replay: QA_HARNESS=../mixar-qa-harness MIXAR_QA_PORT=<port>
QA_SCENARIO_OUT=<dir> python3 tests/qa/node_socket_stale_e2e.py
"""
import json
import os
from pathlib import Path
import sys

_HARNESS = os.environ.get('QA_HARNESS') or str(Path(__file__).resolve().parents[3] / 'mixar-qa-harness')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios'))
from lib import ScenarioFail, run_scenario  # noqa: E402

SCENARIO = 'node_socket_stale'

PROCESS = '''
import os
assert os.environ.get('MIXAR_QA') == '1'
result = {'pid': os.getpid(), 'version': bpy.app.version_string,
          'build_hash': bpy.app.build_hash.decode()}
'''

# Shared helpers, prepended to every case. `_probe` runs one stale access and
# names what it raised; cleanup goes through bpy.data by the unique name.
PRELUDE = '''
import os, uuid

def _material(key):
    mat = bpy.data.materials.new(key)
    try:
        mat.use_nodes = True
    except Exception:
        pass
    nt = mat.node_tree
    if not any(n.bl_idname == 'ShaderNodeBsdfPrincipled' for n in nt.nodes):
        bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
        out = next((n for n in nt.nodes if n.bl_idname == 'ShaderNodeOutputMaterial'), None)
        if out is None:
            out = nt.nodes.new('ShaderNodeOutputMaterial')
        nt.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    return mat, nt

def _probe(fn):
    try:
        fn()
    except ReferenceError:
        return 'ReferenceError'
    except Exception as exc:
        return type(exc).__name__
    return 'no error'

def _run_case(case, body):
    key = 'QA2232_%s_%s' % (case, uuid.uuid4().hex[:8])
    try:
        out = body(key, *_material(key))
    except Exception as exc:
        out = {'error': repr(exc)}
    finally:
        mat = bpy.data.materials.get(key)
        if mat is not None:
            bpy.data.materials.remove(mat)
    out.update(pid=os.getpid(), leftover=bpy.data.materials.get(key) is not None)
    return out
'''

AGENT_SCRIPT = '''
def _agent_script(key, mat, nt):
    out = next(n for n in nt.nodes if n.bl_idname == 'ShaderNodeOutputMaterial')
    bsdf = out.inputs['Surface'].links[0].from_node
    removed = 0
    for nd in list(nt.nodes):
        if nd.bl_idname == 'ShaderNodeBsdfPrincipled' and nd is not bsdf:
            nt.nodes.remove(nd)
            removed += 1

    def write():
        bsdf.inputs['Base Color'].default_value = (0.02, 0.022, 0.026, 1.0)
    return {'removed_self': removed == 1, 'write': _probe(write)}
result = _run_case('agent_script', _agent_script)
'''

KEPT_SOCKET = '''
def _kept_socket(key, mat, nt):
    node = nt.nodes.new('ShaderNodeBsdfPrincipled')
    sock = node.inputs['Base Color']
    nt.nodes.remove(node)

    def write():
        sock.default_value = (0.5, 0.5, 0.5, 1.0)

    def read():
        return tuple(sock.default_value)
    return {'write': _probe(write), 'read': _probe(read)}
result = _run_case('kept_socket', _kept_socket)
'''

KEPT_COLOR_ARRAY = '''
def _kept_color_array(key, mat, nt):
    node = nt.nodes.new('ShaderNodeBsdfPrincipled')
    color = node.inputs['Base Color'].default_value
    nt.nodes.remove(node)

    def write():
        color[0] = 0.25

    def read():
        return color[1]
    return {'write': _probe(write), 'read': _probe(read)}
result = _run_case('kept_color_array', _kept_color_array)
'''

KEPT_INPUTS = '''
def _kept_inputs(key, mat, nt):
    node = nt.nodes.new('ShaderNodeBsdfPrincipled')
    inputs = node.inputs
    nt.nodes.remove(node)

    def lookup():
        inputs['Base Color'].default_value = (0.1, 0.2, 0.3, 1.0)
    return {'lookup': _probe(lookup)}
result = _run_case('kept_inputs', _kept_inputs)
'''

NODES_CLEAR = '''
def _nodes_clear(key, mat, nt):
    node = nt.nodes.new('ShaderNodeBsdfPrincipled')
    sock = node.inputs['Base Color']
    nt.nodes.clear()

    def name():
        return node.name

    def write():
        sock.default_value = (0.5, 0.5, 0.5, 1.0)
    return {'name': _probe(name), 'write': _probe(write)}
result = _run_case('nodes_clear', _nodes_clear)
'''

MATERIAL_REMOVED = '''
def _material_removed(key, mat, nt):
    node = nt.nodes.new('ShaderNodeBsdfPrincipled')
    sock = node.inputs['Base Color']
    bpy.data.materials.remove(mat)

    def name():
        return node.name

    def write():
        sock.default_value = (0.5, 0.5, 0.5, 1.0)
    return {'name': _probe(name), 'write': _probe(write)}
result = _run_case('material_removed', _material_removed)
'''

VALID = '''
def _valid(key, mat, nt):
    want = (0.72, 0.055, 0.035, 1.0)
    node = nt.nodes.new('ShaderNodeBsdfPrincipled')
    other = nt.nodes.new('ShaderNodeBsdfPrincipled')
    sock = node.inputs['Base Color']
    color = sock.default_value
    import gc
    held = [nt.nodes[other.name], other.inputs, other.inputs[0], other.inputs[0].default_value]
    nt.nodes.remove(other)
    del other, held
    gc.collect()
    sock.default_value = want
    got = tuple(round(v, 4) for v in node.inputs['Base Color'].default_value)
    color[3] = 0.5
    array_alive = round(sock.default_value[3], 4) == 0.5
    equal_wrappers = nt.nodes[node.name] == node
    # The script fixed to compare wrappers with `!=` keeps only the linked node
    # (it removes `node` too, so nothing below touches `node`'s wrappers).
    out = next(n for n in nt.nodes if n.bl_idname == 'ShaderNodeOutputMaterial')
    bsdf = out.inputs['Surface'].links[0].from_node
    for nd in list(nt.nodes):
        if nd.bl_idname == 'ShaderNodeBsdfPrincipled' and nd != bsdf:
            nt.nodes.remove(nd)
    bsdf.inputs['Base Color'].default_value = want
    return {'roundtrip': got == tuple(round(v, 4) for v in want),
            'array_alive': array_alive, 'equal_wrappers': equal_wrappers,
            'fixed_script_kept': [n.name for n in nt.nodes
                                  if n.bl_idname == 'ShaderNodeBsdfPrincipled'] == [bsdf.name],
            'fixed_script_color': tuple(round(v, 4) for v in bsdf.inputs['Base Color'].default_value)
                                  == tuple(round(v, 4) for v in want)}
result = _run_case('valid', _valid)
'''

REF = 'ReferenceError'
CASES = (
    # Valid use first, so its verdict is recorded even when a later case kills
    # the unfixed app; then the non-crashing stale shapes; the crashers last.
    ('valid', VALID, {'roundtrip': True, 'array_alive': True, 'equal_wrappers': True,
                      'fixed_script_kept': True, 'fixed_script_color': True}),
    ('agent_script', AGENT_SCRIPT, {'removed_self': True, 'write': REF}),
    ('kept_inputs', KEPT_INPUTS, {'lookup': REF}),
    ('kept_socket', KEPT_SOCKET, {'write': REF, 'read': REF}),
    ('kept_color_array', KEPT_COLOR_ARRAY, {'write': REF, 'read': REF}),
    ('nodes_clear', NODES_CLEAR, {'name': REF, 'write': REF}),
    ('material_removed', MATERIAL_REMOVED, {'name': REF, 'write': REF}),
)


def _write_evidence(evidence):
    out = os.environ.get('QA_SCENARIO_OUT')
    if not out:
        return
    path = Path(out)
    path.mkdir(parents=True, exist_ok=True)
    (path / f'{SCENARIO}.json').write_text(json.dumps(evidence, indent=2, default=str) + '\n')


def _run(qa, evidence):
    qa.step('dismiss_splash', qa.dismiss_splash)
    before = evidence['before'] = qa.step('process_before', qa.eval, PROCESS)
    mismatches = []
    for name, code, want in CASES:
        got = qa.step(name, qa.eval, PRELUDE + code)
        evidence['cases'][name] = got
        diff = {k: (got.get(k), v) for k, v in {**want, 'leftover': False}.items() if got.get(k) != v}
        if 'error' in got:
            diff['error'] = (got['error'], None)
        if got.get('pid') != before['pid']:
            diff['pid'] = (got.get('pid'), before['pid'])
        if diff:
            mismatches.append(f'{name}: {diff}')
    after = evidence['after'] = qa.step('process_after', qa.eval, PROCESS)
    if after['pid'] != before['pid']:
        raise ScenarioFail(f"app restarted: pid {before['pid']} -> {after['pid']}")
    if mismatches:
        raise ScenarioFail('stale node/socket wrappers (got, want): ' + '; '.join(mismatches))
    return {'pid': before['pid'], 'build_hash': before['build_hash'], 'cases': evidence['cases']}


def run(qa):
    evidence = {'scenario': SCENARIO, 'ok': False, 'cases': {}}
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
