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
CATCH_NAMES = _constants.PARALLEL_SOURCE_CATCH_NAMES
RESERVED_BINDINGS = CATCH_NAMES | {'print'}


class SourceAdmissionError(ValueError):
    """Structured pre-launch refusal; no task in the batch has started."""
    code = 'unsupported_cancellation_control'

    def __init__(self, filename, node, reason):
        self.filename = filename
        self.line = getattr(node, 'lineno', 0)
        super().__init__(f'{filename}:{self.line}: {reason}')


def _binding(name, node, filename):
    _identifier(name)
    if name in RESERVED_BINDINGS:
        raise SourceAdmissionError(filename, node, f'Cannot rebind cancellation-policy name {name!r}')


def _cancellation_control(tree, filename):
    """After a trace stop, only a statically bounded unwind may execute.

    Stop-catching handlers and dynamic exception expressions are rejected.
    Finally permits literal local stores, pass and bounded literal output to
    the owned sink. No calls into user functions/bpy, loops, return, or raises.
    Native calls before a stop remain cooperative, with no hard timeout claim.
    """
    cleanup_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            types = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
            if not types or any(not isinstance(t, ast.Name) or t.id not in CATCH_NAMES for t in types):
                raise SourceAdmissionError(filename, node, 'Handler can intercept a stop or uses a dynamic exception type')
        if not isinstance(node, ast.Try):
            continue
        for statement in node.finalbody:
            cleanup_count += 1
            allowed = isinstance(statement, ast.Pass)
            if isinstance(statement, ast.Assign):
                allowed = (all(isinstance(t, ast.Name) for t in statement.targets)
                           and isinstance(statement.value, ast.Constant))
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                call = statement.value
                allowed = (isinstance(call.func, ast.Name) and call.func.id == 'print'
                           and not call.keywords and len(call.args) == 1
                           and isinstance(call.args[0], ast.Constant)
                           and type(call.args[0].value) is str
                           and len(call.args[0].value.encode()) <= _constants.PARALLEL_SOURCE_MAX_CLEANUP_TEXT)
            if not allowed or cleanup_count > _constants.PARALLEL_SOURCE_MAX_CLEANUP_STATEMENTS:
                raise SourceAdmissionError(filename, statement, 'Finally cleanup must be bounded literal stores, pass or literal print')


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
            if isinstance(node.ctx, ast.Store):
                _binding(node.id, node, filename)
        elif isinstance(node, (ast.FunctionDef, ast.arg)):
            _binding(node.name if isinstance(node, ast.FunctionDef) else node.arg, node, filename)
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
                _binding(alias.asname or alias.name, node, filename)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            _binding(node.name, node, filename)
        elif isinstance(node, ast.keyword) and node.arg:
            _identifier(node.arg)
    _cancellation_control(tree, filename)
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
