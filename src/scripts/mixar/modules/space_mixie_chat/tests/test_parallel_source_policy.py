# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preflight admission checks; real execution has separate opt-in app coverage."""
import importlib.util
from pathlib import Path

import pytest

path = Path(__file__).parents[1] / 'core/parallel_source_policy.py'
spec = importlib.util.spec_from_file_location('parallel_policy_under_test', path)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


@pytest.mark.parametrize('source', [
    'import os', 'import _bpy', 'from mathutils import Vector', 'from bpy import *',
    'import bpy as __builtins__', 'x = bpy.app.handlers', 'x = obj.as_pointer()',
    'x = Matrix.__class__', '__builtins__ = {}', 'x = ().__class__.__base__',
    'class Unsafe: pass', '@callback\ndef f(): pass',
    'async def f(): pass', 'def f(x: callback()): pass',
    'bpy.context = None', 'obj.data = None', 'del obj.location',
])
def test_unadmitted_source_fails_preflight(source):
    with pytest.raises((ValueError, SyntaxError)):
        policy.validate_source(source, 'unadmitted.py')


def test_complete_batch_validates_before_capability_preparation(monkeypatch):
    calls = []
    monkeypatch.setattr(policy, 'worker_builtins', lambda: calls.append(True))
    with pytest.raises(ValueError):
        policy.prepare_batch([{'source': 'print("must not run")'}, {'source': 'import os'}])
    assert calls == []
    with pytest.raises(SyntaxError):
        policy.prepare_batch([{'source': 'break'}])
    assert calls == []


def test_source_limits_and_record_boundary(monkeypatch):
    monkeypatch.setattr(policy, 'worker_builtins', dict)
    with pytest.raises(ValueError):
        policy.prepare_batch([])
    with pytest.raises(ValueError):
        policy.prepare_batch([{'source': '', 'bindings': {'obj': object()}}])
    with pytest.raises(ValueError):
        policy.validate_source('#' * (policy.MAX_SOURCE_BYTES + 1), 'large.py')
    records = policy.prepare_batch([{'source': 'x = 1'}, {'source': 'x = 2'}])
    assert records[0]['builtins'] is not records[1]['builtins']
    assert records[0]['bindings'] is not records[1]['bindings']


def test_modeling_and_python_computation_are_admitted():
    policy.validate_source('''
import bpy
from mathutils import Matrix
from math import sin, pi
from time import thread_time

def points(n):
    return [(x, y, sin(pi*x/n)) for y in range(n) for x in range(n)]
mesh = bpy.data.meshes.new('surface')
mesh.from_pydata(points(12), [], [])
obj = bpy.data.objects.new('surface', mesh)
bpy.context.scene.collection.objects.link(obj)
obj.location = (1, 2, 3)
for step in range(10):
    mesh.transform(Matrix.Translation((0.125, 0, 0)))
__result__ = {'object': obj, 'point_count': len(mesh.vertices)}
''', 'model.py')


def test_worker_imports_expose_readonly_capabilities_not_real_modules(monkeypatch):
    import sys
    from types import SimpleNamespace
    context, data = object(), object()
    cube, plane = object(), object()
    native_matrix = SimpleNamespace(**{name: object() for name in
                                      ('Identity', 'Translation', 'Rotation', 'Scale', 'Diagonal')})
    monkeypatch.setitem(sys.modules, 'bpy', SimpleNamespace(context=context, data=data,
        ops=SimpleNamespace(mesh=SimpleNamespace(primitive_cube_add=cube, primitive_plane_add=plane))))
    monkeypatch.setitem(sys.modules, 'mathutils', SimpleNamespace(Matrix=native_matrix))
    values = policy.worker_builtins()
    importer = values['__import__']
    bpy_api = importer('bpy', fromlist=None)
    assert bpy_api.context is context and bpy_api.data is data
    assert bpy_api.ops.mesh.primitive_cube_add is cube
    assert 'open' not in values and 'eval' not in values and 'getattr' not in values
    with pytest.raises(AttributeError):
        bpy_api.context = None
    with pytest.raises(AttributeError):
        bpy_api.ops.mesh.primitive_cube_add = None
    matrix = importer('mathutils', fromlist=('Matrix',)).Matrix
    with pytest.raises(AttributeError):
        matrix.x = None
    with pytest.raises(ImportError):
        importer('_bpy')
    with pytest.raises(ImportError):
        importer('mathutils', fromlist=('Vector',))
    with pytest.raises(ImportError):
        importer('bpy', level=1)


@pytest.mark.parametrize('objects,active', [
    ({'__result__': 'Cube'}, None), ({'bpy': 'Cube'}, None), ({'for': 'Cube'}, None),
    ({'not valid': 'Cube'}, None), ({'K': 'Cube'}, None), ({'obj': ''}, None), ({'obj': 42}, None),
    ({'obj': 'Cube'}, 'missing'), ({'obj': 'Cube'}, 42),
])
def test_declaration_shapes_reject_before_capability_preparation(monkeypatch, objects, active):
    calls = []
    monkeypatch.setattr(policy, 'worker_builtins', lambda: calls.append(True))
    with pytest.raises(ValueError):
        policy.prepare_batch([{'source': 'pass', 'objects': objects, 'active_object': active}])
    assert not calls


def test_scene_declarations_can_validate_without_retaining_factory_capabilities(monkeypatch):
    calls = []
    monkeypatch.setattr(policy, 'worker_builtins', lambda: calls.append(True) or {})
    records = policy.prepare_batch([{'source': 'target.location.x = 2',
                                     'objects': {'target': 'Cube', 'other': 'Another'},
                                     'active_object': 'other'}], capabilities=False)
    assert not calls and 'builtins' not in records[0]
    assert records[0]['object_names'] == {'target': 'Cube', 'other': 'Another'}
    assert records[0]['active_alias'] == 'other'
    assert records[0]['bindings'] == {}
    policy.initialize_capabilities(records)
    assert calls == [True]
