# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Experimental cooperative source batches in the open no-GIL GUI scene.

submit returns immediately. Poll status from Main, or cancel cooperatively.
The latest accepted batch replaces unretained receipts; retain=True keeps a
receipt until explicit release (at most eight retained handles). Admission
uses parallel_source_policy; arbitrary bpy scripts are not supported.
"""
import json
import math
import sys
import threading

from . import parallel_source_policy as policy
from .parallel_source_batch import _plain, _error_text, _error_info, _unique_keys
from .parallel_source_scene import bind_current


def _main():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('GUI batch control requires Main')


def submit(scripts, *, timeout_seconds=60, retain=False):
    """Queue 1..64 source records; names resolve when native admission begins."""
    import _bpy
    _main()
    payload = json.dumps({'scripts': scripts, 'timeout_seconds': timeout_seconds},
                         allow_nan=False)
    handle = _bpy._mixar_task_gui_control('submit', payload)
    if retain:
        try:
            _bpy._mixar_task_gui_control('retain', handle)
        except BaseException:
            _bpy._mixar_task_gui_control('cancel', handle)
            raise
    return handle


def release(handle):
    """Drop a terminal receipt; never abandon live workers."""
    import _bpy
    _main()
    _bpy._mixar_task_gui_control('release', handle)


def status(handle):
    """Return state and a plain completed receipt without touching scene data."""
    import _bpy
    _main()
    value = _bpy._mixar_task_gui_control('status', handle)
    value['receipt'] = json.loads(value['receipt']) if value['receipt'] else None
    return value


def cancel(handle):
    """Keep running work owned until every worker joins; no automatic rollback."""
    import _bpy
    _main()
    _bpy._mixar_task_gui_control('cancel', handle)


def _prepare(payload):
    import bpy, _bpy
    _main()
    expected_gil = getattr(_bpy, '_mixar_parallel_gui_gil_control', False)
    if bpy.app.background or sys._is_gil_enabled() != expected_gil:
        raise RuntimeError('Live batch GIL state does not match the opted-in runtime')
    manifest = json.loads(payload, object_pairs_hook=_unique_keys,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    if type(manifest) is not dict or set(manifest) - {'scripts', 'timeout_seconds'}:
        raise ValueError('GUI manifest accepts scripts and timeout_seconds')
    seconds = manifest.get('timeout_seconds', 60)
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 300:
        raise ValueError('timeout_seconds must be finite and in (0, 300]')
    if bpy.context.mode != 'OBJECT':
        raise RuntimeError('Start the parallel batch in Object mode')
    prepared = policy.prepare_batch(manifest.get('scripts'), capabilities=False)
    scene = bind_current(prepared)
    policy.initialize_capabilities(prepared)
    if sys._is_gil_enabled() != expected_gil:
        raise RuntimeError('A dependency changed the GIL during preparation')
    return prepared, scene, seconds


def _complete(batch, error):
    import _bpy
    _main()
    def describe(value):
        return _error_info(value)
    if batch is None:
        return json.dumps({'ok': False, 'error': describe(error)}, allow_nan=False)
    rows = []
    for row in batch['tasks']:
        out = {key: row[key] for key in ('task_index', 'filename', 'status', 'stdout',
            'native_thread_id', 'conflicts', 'python_execution_events', 'launched', 'execution_started')}
        out.update(error=describe(row['error']), publication_error=describe(row['publication_error']))
        try:
            out.update(result=_plain(row['result'], [policy.MAX_RESULT_ITEMS]),
                       created_ids=_plain(row['created_ids'], [policy.MAX_RESULT_ITEMS]),
                       removed_created_ids=_plain(row.get('removed_created_ids', ()), [policy.MAX_RESULT_ITEMS]),
                       affected_ids=[{'id': _plain(item['id'], [policy.MAX_RESULT_ITEMS]),
                                      **{key: item[key] for key in ('geometry', 'transform', 'relations', 'shading')}}
                                     for item in row['affected_ids'] or ()],
                       serialization_error=None)
        except (ValueError, TypeError, ReferenceError) as exc:
            out.update(result=None, created_ids=[], removed_created_ids=[], serialization_error=_error_text(exc))
        rows.append(out)
    receipt = {key: batch[key] for key in ('worker_wall_seconds', 'main_dispatch_executed', 'undo_recorded')}
    receipt.update(scope='experimental_live_gui_shared_scene', tasks=rows,
        gil_enabled=sys._is_gil_enabled(), error=describe(error),
        launch_error=describe(batch['launch_error']), undo_error=describe(batch['undo_error']))
    receipt['ok'] = (error is None and batch['launch_error'] is None and batch['undo_error'] is None
        and batch['undo_recorded'] and receipt['gil_enabled'] == getattr(_bpy, '_mixar_parallel_gui_gil_control', False)
        and all(row['status'] == 'success' and not row['serialization_error'] for row in rows))
    return json.dumps(receipt, allow_nan=False)
