# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Admission for cooperative external programs; NOT a hostile-code sandbox."""
import ast
import builtins
import keyword
from collections import namedtuple

# File-based loading avoids starting the UI/bootstrap package in isolated mode.
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    '_mixar_parallel_constants', Path(__file__).parents[1] / 'constants.py')
_constants = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_constants)
MAX_SOURCE_BYTES = _constants.PARALLEL_SOURCE_MAX_SOURCE_BYTES
MAX_BATCH_BYTES = _constants.PARALLEL_SOURCE_MAX_BATCH_BYTES
MAX_AST_NODES = _constants.PARALLEL_SOURCE_MAX_AST_NODES
READ_ATTRIBUTES = _constants.PARALLEL_SOURCE_READ_ATTRIBUTES
WRITE_ATTRIBUTES = _constants.PARALLEL_SOURCE_WRITE_ATTRIBUTES
BUILTIN_NAMES = _constants.PARALLEL_SOURCE_BUILTIN_NAMES
ALLOWED_NODES = _constants.PARALLEL_SOURCE_ALLOWED_NODES
IMPORTS = _constants.PARALLEL_SOURCE_IMPORTS
MAX_INPUT_BYTES = _constants.PARALLEL_SOURCE_MAX_INPUT_BYTES
MAX_RESULT_ITEMS = _constants.PARALLEL_SOURCE_MAX_RESULT_ITEMS


def _identifier(name):
    if name.startswith('__') and name != '__result__':
        raise ValueError(f'Parallel source does not admit name {name!r}')


def validate_source(source, filename):
    if type(source) is not str or type(filename) is not str:
        raise TypeError('Source and filename must be exact strings')
    if (not filename or len(filename.encode()) > 1024 or '\0' in filename or
            len(source.encode()) > MAX_SOURCE_BYTES or '\0' in source):
        raise ValueError('Invalid parallel source size or filename')
    tree = ast.parse(source, filename=filename, mode='exec')
    count = 0
    for node in ast.walk(tree):
        count += 1
        if count > MAX_AST_NODES:
            raise ValueError('Parallel source has too many syntax nodes')
        kind = type(node).__name__
        if kind not in ALLOWED_NODES:
            raise ValueError(f'{filename}:{getattr(node, "lineno", 0)}: {kind} is not admitted')
        if isinstance(node, ast.Name):
            _identifier(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.arg)):
            _identifier(node.name if isinstance(node, ast.FunctionDef) else node.arg)
            if isinstance(node, ast.FunctionDef) and (node.decorator_list or node.returns or getattr(node, "type_params", ())):
                raise ValueError('Decorators, return annotations and type parameters are not admitted')
            if isinstance(node, ast.arg) and node.annotation:
                raise ValueError('Argument annotations are not admitted')
        elif isinstance(node, ast.Attribute):
            allowed = WRITE_ATTRIBUTES if isinstance(node.ctx, ast.Store) else READ_ATTRIBUTES
            if node.attr not in allowed:
                raise ValueError(f'{filename}:{node.lineno}: attribute {node.attr!r} is not admitted')
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom):
                if node.level or node.module not in IMPORTS:
                    raise ValueError('Only admitted absolute module imports are supported')
                if any(a.name not in IMPORTS[node.module] for a in node.names):
                    raise ValueError(f'Unadmitted import from {node.module}')
            elif any(a.name not in IMPORTS for a in node.names):
                raise ValueError('Unadmitted module import')
            for alias in node.names:
                _identifier(alias.asname or alias.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            _identifier(node.name)
        elif isinstance(node, ast.keyword) and node.arg:
            _identifier(node.arg)
    # Fail the whole batch on semantic compile errors (e.g. break outside loop).
    compile(tree, filename, 'exec')


def _namespace(name, **values):
    return namedtuple(name, values)(**values)


def worker_builtins():
    """Main only: preload audited symbols; workers never import real modules."""
    import bpy
    import math
    import mathutils
    import time

    class MatrixFactory(namedtuple('MatrixConstructors', 'Identity Translation Rotation Scale Diagonal')):
        __slots__ = ()

        def __call__(self, *args):
            return mathutils.Matrix(*args)

    modules = {
        'bpy': _namespace('ParallelBpy', context=bpy.context, data=bpy.data,
                         ops=_namespace('ParallelOps', mesh=_namespace(
                             'ParallelMeshOps', primitive_cube_add=bpy.ops.mesh.primitive_cube_add,
                             primitive_plane_add=bpy.ops.mesh.primitive_plane_add))),
        'mathutils': _namespace('ParallelMathutils', Matrix=MatrixFactory(
            *(getattr(mathutils.Matrix, name) for name in MatrixFactory._fields))),
        'math': _namespace('ParallelMath', **{name: getattr(math, name) for name in IMPORTS['math']}),
        'time': _namespace('ParallelTime', thread_time=time.thread_time),
    }

    def admitted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in modules or any(item not in IMPORTS[name] for item in (fromlist or ())):
            raise ImportError('Import is outside the parallel source contract')
        return modules[name]

    result = {name: getattr(builtins, name) for name in BUILTIN_NAMES}
    result['__import__'] = admitted_import
    return result


def _declarations(record):
    objects = record.get('objects', {})
    if type(objects) is not dict or len(objects) > 64:
        raise ValueError('objects must map at most 64 aliases to Object names')
    for alias, name in objects.items():
        if (type(alias) is not str or not alias.isidentifier() or keyword.iskeyword(alias) or
                alias.startswith('__') or alias in IMPORTS or alias in BUILTIN_NAMES or
                ast.parse(alias, mode='eval').body.id != alias):
            raise ValueError('Object alias must be a canonical, non-reserved Python identifier')
        if type(name) is not str or not name or len(name.encode()) > 1024 or '\0' in name:
            raise ValueError('Object name must be an exact bounded non-empty string')
    active = record.get('active_object', next(iter(objects), None))
    if active is not None and (type(active) is not str or active not in objects):
        raise ValueError('active_object must name a declared alias or be null')
    return dict(objects), active


def initialize_capabilities(prepared):
    # Called only after optional file replacement and complete name resolution.
    for record in prepared:
        record['builtins'] = worker_builtins()


def prepare_batch(records, *, capabilities=True):
    if type(records) is not list or not 1 <= len(records) <= 64:
        raise ValueError('Parallel batch requires 1..64 script records')
    prepared = []
    total = 0
    for index, record in enumerate(records):
        if type(record) is not dict or set(record) - {'source', 'filename', 'objects', 'active_object'} or 'source' not in record:
            raise ValueError('A script record accepts source, filename, objects and active_object')
        source, filename = record['source'], record.get('filename', f'<parallel-{index}>')
        validate_source(source, filename)
        total += len(source.encode())
        if total > MAX_BATCH_BYTES:
            raise ValueError('Parallel batch source exceeds byte limit')
        objects, active = _declarations(record)
        prepared.append({'source': source, 'filename': filename, 'bindings': {},
                         'object_names': objects, 'active_alias': active})
    # Import/prepare only after every source has passed. Builtins dictionaries
    # and facades are separate for each task; runner supplies its own print sink.
    if capabilities:
        initialize_capabilities(prepared)
    return prepared
