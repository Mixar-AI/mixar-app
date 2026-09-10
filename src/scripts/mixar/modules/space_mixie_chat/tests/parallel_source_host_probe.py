# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Installed fixed diagnostic for the actual Main-owned source host API.

Native admission opens only for this fixed program; normal startup cannot invoke
it. Worker markers are test-only capabilities, never part of source admission.
The final live batch is deliberately left for WM_exit_ex to cancel and drain.
"""
import importlib.util
import json
from pathlib import Path
import queue
import sys
import threading
import time

import _bpy
import bpy

control = _bpy._mixar_task_source_control


def rejects(kind, call):
    try:
        call()
    except kind as error:
        return error
    raise AssertionError(f'Expected {kind.__name__}')


def until(check, timeout=10):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, 'Source host probe timed out'
        time.sleep(0.0005)


def run():
    path = Path(__file__).parents[1] / 'core/parallel_source_batch.py'
    spec = importlib.util.spec_from_file_location('_mixar_source_host_controller', path)
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    output = Path(_bpy._mixar_parallel_diagnostic_output) / 'source-host'
    output.mkdir(exist_ok=False)
    expected_gil = not _bpy._mixar_parallel_diagnostic_no_gil
    assert sys._is_gil_enabled() == expected_gil

    def manifest(name, source, count=10):
        result = output / (name + '.json')
        result.write_text(json.dumps({'timeout_seconds': 30, 'scripts': [
            {'filename': f'{name}-{i}.py', 'source': source.replace('INDEX', str(i))}
            for i in range(count)]}))
        return result

    # A failed controller constructor must release its already opened host.
    invalid = manifest('invalid', 'import os\n')
    rejects(ValueError, lambda: core.SourceBatch(invalid, output/'invalid'))
    assert not (output/'invalid').exists()
    token = control('open')
    rejects(RuntimeError, lambda: control('open'))
    rejects(TypeError, lambda: control('poll', True))
    rejects(ReferenceError, lambda: control('poll', token + 1))
    rejects(RuntimeError, lambda: control('poll', token))
    rejects(ValueError, lambda: control('unknown', token))
    rejects(ValueError, lambda: control('bad\0operation', token))
    rejects(TypeError, lambda: control('close', token, None))
    called = []

    class Deadline:
        def __float__(self):
            called.append(True)
            return 1.0

    rejects(TypeError, lambda: control('start', token, [], None, Deadline()))
    assert not called
    rejects(ValueError, lambda: control('start', token, [], None, 1))
    control('close', token)
    replacement = control('open')
    assert replacement > token
    rejects(ReferenceError, lambda: control('close', token))
    control('close', replacement)

    source = '''import bpy
bpy.ops.mesh.primitive_cube_add(size=1, location=(INDEX * 2, 0, 0))
obj = bpy.context.active_object
obj.scale.z = 1 + INDEX / 8
__result__ = {'name': obj.name, 'index': INDEX}
'''
    batch = core.SourceBatch(manifest('success', source), output/'success')
    # Main actions are needed by ten workers, so a single tick cannot finish.
    assert not batch.poll()
    rejects(RuntimeError, batch.finish)
    rejects(RuntimeError, lambda: control('close', batch._token))
    rejects(RuntimeError, lambda: control('start', batch._token, [], None, 1))
    rejects(RuntimeError, lambda: control('open'))
    independent = sum(i * i for i in range(1000))
    assert independent == 332833500
    foreign = queue.Queue()

    def foreign_calls():
        try:
            rejects(RuntimeError, lambda: control('open'))
            rejects(RuntimeError, lambda: control('cancel', batch._token))
            rejects(RuntimeError, batch.poll)
            rejects(RuntimeError, batch.finish)
            rejects(RuntimeError, lambda: len(bpy.data.objects))
            foreign.put(True)
        except BaseException as error:
            foreign.put(error)

    thread = threading.Thread(target=foreign_calls)
    thread.start()
    thread.join(5)
    assert not thread.is_alive() and foreign.get_nowait() is True
    assert not batch._done
    until(batch.poll)
    # Native finish is cached before Python persistence/host release.
    native = control('finish', batch._token)
    assert control('finish', batch._token) is native
    receipt = batch.finish()
    saved = output/'success'/'parallel-scripts.blend'
    saved_stamp = saved.stat().st_mtime_ns
    assert batch.finish() is receipt and saved.stat().st_mtime_ns == saved_stamp
    assert batch.poll() and batch.cancel() is None
    rejects(ReferenceError, lambda: control('poll', batch._token))
    assert receipt['mesh_objects'] == 10 and receipt['main_selection_preserved']
    assert all(row['status'] == 'success' for row in receipt['tasks'])
    assert len({row['native_thread_id'] for row in receipt['tasks']}) == 10

    spec = importlib.util.spec_from_file_location('_mixar_main_access_probe',
        Path(__file__).with_name('parallel_main_access_probe.py'))
    main_probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(main_probe)
    main_access = main_probe.run(core, output, saved,
                                [row['result']['name'] for row in receipt['tasks']])

    # Test-only completion markers give deterministic partial-edit evidence.
    # Main never reads live bpy state while waiting for these plain messages.
    original_prepare = core._prepare
    marks = queue.Queue()

    def prepare_with_marker(*args):
        info, records, scene, seconds = original_prepare(*args)
        for record in records:
            record['builtins']['mark_created'] = marks.put
        return info, records, scene, seconds

    core._prepare = prepare_with_marker
    looping = source.replace("__result__ = {'name': obj.name, 'index': INDEX}",
                             'mark_created(INDEX)\nwhile True:\n    value = 1 + 1')
    partial_paths = []
    for name in ('cancel', 'exception'):
        batch = core.SourceBatch(manifest(name, looping), output/name)
        seen = set()

        def created():
            assert not batch.poll()
            while not marks.empty():
                seen.add(marks.get_nowait())
            return seen == set(range(10))

        until(created)
        if name == 'cancel':
            batch.cancel()
            until(batch.poll)
            error = rejects(RuntimeError, batch.finish)
            assert 'results and scene were saved' in str(error)
            assert rejects(RuntimeError, batch.finish) is error
        else:
            original = LookupError('Main controller error must survive cancellation')
            try:
                with batch:
                    raise original
            except LookupError as error:
                assert error is original
            else:
                raise AssertionError('Context manager swallowed the Main error')
        assert batch._done and batch.poll()
        partial = json.loads((output/name/'result.json').read_text())
        assert partial['mesh_objects'] == 10 and partial['undo_recorded']
        assert partial['main_selection_preserved']
        assert all(row['status'] == 'error' and row['error']['type'] == 'InterruptedError'
                   for row in partial['tasks'])
        partial_paths.append(str(output/name/'parallel-scripts.blend'))
    core._prepare = original_prepare

    # Admission must be reusable after both exception paths, and old handles
    # must never address the new host. No scene is read while workers are live.
    next_batch = core.SourceBatch(manifest('after-cancel', source, 1), output/'after-cancel')
    rejects(ReferenceError, lambda: control('cancel', batch._token))
    assert next_batch.wait()['mesh_objects'] == 1
    assert batch.poll()
    assert sys._is_gil_enabled() == expected_gil
    proof = {'gil_enabled': expected_gil, 'main_access': main_access, 'start_returned_with_live_workers': True,
             'main_metadata_work_while_live': independent,
             'foreign_thread_rejected': True, 'stale_handles_rejected': True,
             'cached_native_finish': True, 'single_persistence': True,
             'constructor_failure_released_host': True,
             'cancel_partial_objects': 10, 'exception_partial_objects': 10,
             'original_main_exception_preserved': True,
             'successful_scene': str(saved), 'partial_scenes': partial_paths}

    cancel_spec = importlib.util.spec_from_file_location('_mixar_cancellation_probe',
        Path(__file__).with_name('parallel_cancellation_probe.py'))
    cancel_probe = importlib.util.module_from_spec(cancel_spec)
    cancel_spec.loader.exec_module(cancel_probe)
    proof['cancellation_admission'] = cancel_probe.run(core, output)

    # Shutdown is a real process-exit test. With a 300-second deadline and a
    # never-ending program, successful prompt exit requires native exit drain.
    records = core._policy().prepare_batch([
        {'source': 'while True:\n    value = 1 + 1', 'filename': f'abandoned-{i}.py'}
        for i in range(10)])
    abandoned = control('open')
    scene = bpy.context.scene
    control('start', abandoned, records, scene, 300)
    assert not control('poll', abandoned)
    control('cancel', abandoned)
    proof['cancel_followed_by_exit'] = True
    proof['unfinished_host_left_for_exit'] = True
    (output/'proof.json').write_text(json.dumps(proof, indent=2)+'\n')
    print('MIXAR_SOURCE_HOST_PROBE_PASSED')
