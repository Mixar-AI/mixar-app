# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Installed Main controller for the isolated external-script CLI."""
import importlib.util
import json
import math
from pathlib import Path
import sys
import threading
import time


def _policy(name='parallel_source_policy'):
    path = Path(__file__).with_name(name + '.py')
    spec = importlib.util.spec_from_file_location('_mixar_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate manifest key: {key}')
        result[key] = value
    return result


def _plain(value, budget, depth=0):
    import bpy
    budget[0] -= 1
    if budget[0] < 0 or depth > 32:
        raise ValueError('Task result exceeds serialization limit')
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    if type(value) in (tuple, list):
        return [_plain(item, budget, depth + 1) for item in value]
    if type(value) is dict and all(type(key) is str for key in value):
        return {key: _plain(item, budget, depth + 1) for key, item in value.items()}
    if isinstance(value, (bpy.types.Object, bpy.types.Mesh, bpy.types.Scene, bpy.types.Material)):
        return {'id_type': type(value).__name__, 'name': value.name}
    raise TypeError('Task result is not a supported plain value or created ID')


def _error_text(error):
    # Exception arguments may retain task-owned views whose scopes have ended.
    # Formatting must not prevent saving already completed/partial worker edits.
    try:
        return str(error)
    except BaseException as formatting_error:
        return f'<message unavailable: {type(formatting_error).__name__}>'


def _error_info(error):
    if error is None:
        return None
    info = {'type': type(error).__name__, 'message': _error_text(error)}
    if type(error).__name__ == 'SourceAdmissionError':
        info.update(code=error.code, filename=error.filename, line=error.line)
    return info


def _require_main():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('Source controller requires Main')


class SourceBatch:
    """Main-owned controller across polling ticks; isolated source mode only.

    Keep this object until finish, or use its context manager. There is no
    __del__ cleanup: Python GC may run on a worker. Native exit cleanup drains
    abandoned handles before scene teardown, but does not save their output.
    """
    def __init__(self, input_path, output_path):
        import _bpy
        _require_main()
        self._done = False
        self._value = self._error = None
        self._token = _bpy._mixar_task_source_control('open')
        try:
            self._info, prepared, scene, seconds = _prepare(input_path, output_path)
            _bpy._mixar_task_source_control('start', self._token, prepared, scene, seconds)
        except BaseException:
            _bpy._mixar_task_source_control('close', self._token)
            raise

    def poll(self):
        import _bpy
        _require_main()
        return self._done or _bpy._mixar_task_source_control('poll', self._token)

    def cancel(self):
        import _bpy
        _require_main()
        if not self._done:
            _bpy._mixar_task_source_control('cancel', self._token)

    def wait(self):
        while not self.poll():
            time.sleep(0.0005)
        return self.finish()

    def finish(self):
        import bpy, _bpy
        _require_main()
        if self._done:
            if self._error is not None:
                raise self._error
            return self._value
        if not self.poll():
            raise RuntimeError('Source batch still has live workers')
        try:
            batch = _bpy._mixar_task_source_control('finish', self._token)
            info = self._info
            selection_preserved = (bpy.context.active_object is info['active'] and
                set(bpy.context.selected_objects) == set(info['selected']))
            assert sys._is_gil_enabled() == info['gil']
            self._value = _save_batch(batch, info['output'], info['gil'], info['source'],
                                      selection_preserved, info['max_result_items'])
            return self._value
        except BaseException as exc:
            self._error = exc
            raise
        finally:
            self._done = True
            _bpy._mixar_task_source_control('close', self._token)

    def __enter__(self):
        _require_main()
        return self

    def __exit__(self, exc_type, exc, traceback):
        _require_main()
        if not self._done:
            self.cancel()
            try:
                self.wait()
            except BaseException:
                if exc_type is None:
                    raise
        return False


def run(input_path, output_path):
    with SourceBatch(input_path, output_path) as batch:
        return batch.wait()


def _prepare(input_path, output_path):
    import bpy
    import _bpy
    expected_gil = not _bpy._mixar_parallel_diagnostic_no_gil
    assert bpy.app.background and 'bootstrap' not in sys.modules
    assert sys._is_gil_enabled() == expected_gil
    policy = _policy()
    with Path(input_path).open('rb') as stream:
        payload = stream.read(policy.MAX_INPUT_BYTES + 1)
    if len(payload) > policy.MAX_INPUT_BYTES:
        raise ValueError('Parallel input exceeds byte limit')
    manifest = json.loads(payload, object_pairs_hook=_unique_keys,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    if type(manifest) is not dict or set(manifest) - {'scripts', 'timeout_seconds', 'blend_file'}:
        raise ValueError('Manifest accepts scripts, timeout_seconds and blend_file')
    seconds = manifest.get('timeout_seconds', 60)
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 300:
        raise ValueError('timeout_seconds must be finite and in (0, 300]')
    prepared = policy.prepare_batch(manifest.get('scripts'), capabilities=False)
    assert sys._is_gil_enabled() == expected_gil
    output = Path(output_path)
    if output.exists():
        raise FileExistsError('Parallel output directory must not exist')
    scene = _policy('parallel_source_scene').load_and_bind(manifest.get('blend_file'), prepared)
    policy.initialize_capabilities(prepared)
    assert sys._is_gil_enabled() == expected_gil
    main_active, main_selected = bpy.context.active_object, tuple(bpy.context.selected_objects)
    output.mkdir(parents=True, exist_ok=False)
    info = {'gil': expected_gil, 'output': output, 'source': manifest.get('blend_file'),
            'active': main_active, 'selected': main_selected,
            'max_result_items': policy.MAX_RESULT_ITEMS}
    return info, prepared, scene, seconds


def _save_batch(batch, output, expected_gil, source_blend, selection_preserved, max_result_items,
                *, scope='external_admitted_sources_shared_scene'):
    """Main host persistence shared with native launch-failure diagnostics."""
    import bpy
    rows = []
    for row in batch['tasks']:
        result, serialization_error = None, None
        try:
            result = _plain(row['result'], [max_result_items])
        except (ValueError, TypeError, ReferenceError) as exc:
            serialization_error = str(exc)
        rows.append({key: row[key] for key in ('task_index', 'filename', 'status', 'stdout',
                                               'native_thread_id', 'conflicts', 'python_execution_events',
                                               'launched', 'execution_started')})
        rows[-1].update(result=result, serialization_error=serialization_error,
                        error=None if row['error'] is None else {
                            'type': type(row['error']).__name__, 'message': _error_text(row['error'])},
                        publication_error=None if row['publication_error'] is None else _error_text(row['publication_error']),
                        created_ids=_plain(row['created_ids'], [max_result_items]),
                        removed_created_ids=_plain(row.get('removed_created_ids', ()), [max_result_items]),
                        affected_ids=[{'id': _plain(item['id'], [max_result_items]),
                                       **{key: item[key] for key in ('geometry', 'transform', 'relations', 'shading')}}
                                      for item in row['affected_ids'] or ()])
    bpy.context.view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=str(output / 'parallel-scripts.blend'))
    receipt = {'scope': scope, 'gil_enabled': expected_gil,
               'startup_scripts_skipped': True, 'tasks': rows,
               'source_blend': source_blend,
               'launch_error': None if batch['launch_error'] is None else {
                   'type': type(batch['launch_error']).__name__, 'message': _error_text(batch['launch_error'])},
               'main_selection_preserved': selection_preserved,
               'undo_recorded': batch['undo_recorded'],
               'undo_error': None if batch['undo_error'] is None else _error_text(batch['undo_error']),
               'worker_wall_seconds': batch['worker_wall_seconds'],
               'main_dispatch_executed': batch['main_dispatch_executed'],
               'native_node_values': batch.get('native_node_values'),
               'native_node_links': batch.get('native_node_links'),
               'mesh_objects': sum(obj.type == 'MESH' for obj in bpy.context.scene.objects)}
    (output / 'result.json').write_text(json.dumps(receipt, indent=2, allow_nan=False) + '\n')
    print('MIXAR_PARALLEL_SOURCES_FINISHED', output)
    if receipt['launch_error']:
        raise RuntimeError('Parallel batch launch failed; results and scene were saved')
    if receipt['undo_error'] or not receipt['undo_recorded']:
        raise RuntimeError('Batch undo checkpoint failed; results and scene were saved')
    if not selection_preserved:
        raise RuntimeError('Parallel execution changed Main selection; results and scene were saved')
    if any(row['status'] != 'success' or row['serialization_error'] for row in rows):
        raise RuntimeError('Parallel batch contains attributed errors; results and scene were saved')

    return receipt
