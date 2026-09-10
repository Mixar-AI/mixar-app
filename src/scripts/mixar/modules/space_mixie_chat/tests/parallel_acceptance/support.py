# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Owned-process evidence. A watchdog kill is always a failed test."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time

BASE = ['--background', '--factory-startup', '--disable-autoexec']
HERE = Path(__file__).resolve().parent


def write(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def executable(value):
    path = Path(value).expanduser().resolve(strict=True)
    if path.suffix == '.app':
        path = path / 'Contents/MacOS/Mixar'
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f'Not an executable: {path}')
    return path


def owned_run(command, folder, *, env=None, timeout=120, expected=(0,), interrupt_grace=0):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    receipt = {'command': list(map(str, command)), 'watchdog_killed': False}
    write(folder / 'process.json', receipt)
    with (folder / 'process.log').open('wb') as log:
        process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=os.name != 'nt')
        receipt['pid'] = process.pid
        write(folder / 'process.json', receipt)
        try:
            receipt['returncode'] = process.wait(timeout=timeout)
        except BaseException as error:
            receipt.update(watchdog_killed=isinstance(error, subprocess.TimeoutExpired),
                           interrupted=not isinstance(error, subprocess.TimeoutExpired))
            if interrupt_grace and os.name != 'nt':
                # Let pytest unwind owned child-app fixtures before stopping its session.
                try:
                    os.killpg(process.pid, signal.SIGINT)
                    process.wait(timeout=interrupt_grace)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass
            if os.name == 'nt':
                if process.poll() is None:
                    process.kill()
            else:
                # The new session belongs only to this invocation, never the user's app.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            receipt['returncode'] = process.wait()
            raise
        finally:
            receipt['seconds'] = time.monotonic() - started
            write(folder / 'process.json', receipt)
    assert receipt['returncode'] in expected, f'Process failed: {folder / "process.log"}'
    return receipt


class App:
    def __init__(self, binary, folder):
        self.binary = executable(binary)
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.sha256 = digest(self.binary)
        self.environment = dict(os.environ,
            MIXAR_USER_RESOURCES=str(self.folder / 'resources'),
            MIXAR_OPERATION_HISTORY_DIR=str(self.folder / 'history'),
            BLENDER_USER_CONFIG=str(self.folder / 'resources/config'))
        for key in ('PYTHONHOME', 'PYTHONPATH', 'PYTHON_GIL', 'MIXAR_PARALLEL_GUI_NO_GIL',
                    'MIXAR_PARALLEL_GUI_GIL_CONTROL'):
            self.environment.pop(key, None)

    def run(self, name, arguments, *, expected=(0,), timeout=120):
        assert digest(self.binary) == self.sha256, 'Executable changed before launch'
        result = owned_run([str(self.binary), *map(str, arguments)], self.folder / name,
                           env=self.environment, timeout=timeout, expected=expected)
        assert digest(self.binary) == self.sha256, 'Executable changed during run'
        return result

    def python(self, name, source, *, expected=(0,), timeout=120):
        path = self.folder / (name + '.py')
        with path.open('x') as stream:
            stream.write(source)
        return self.run(name, [*BASE, '--python-exit-code', '1', '--python', path],
                        expected=expected, timeout=timeout)

    def batch(self, name, records, *, mode='nogil', fixture=None, deadline=60,
              expected=(0,), timeout=90):
        manifest = self.folder / (name + '-input.json')
        payload = {'scripts': records, 'timeout_seconds': deadline}
        if fixture is not None:
            payload['blend_file'] = str(fixture)
        contents=json.dumps(payload,indent=2,allow_nan=False)+'\n'
        with manifest.open('x') as stream:
            stream.write(contents)
        output = self.folder / (name + '-scene')
        process = self.run(name, [*BASE, '--', '--mixar-parallel-scripts', mode, manifest, output],
                           expected=expected, timeout=timeout)
        receipt = output / 'result.json'
        return process, json.loads(receipt.read_text()) if receipt.exists() else None, output


def successful(receipt, count, mode):
    assert receipt is not None, 'Missing terminal receipt'
    assert receipt['gil_enabled'] is (mode == 'gil')
    assert receipt['startup_scripts_skipped'] and receipt['main_selection_preserved']
    assert receipt['undo_recorded'] and not receipt['undo_error'] and not receipt['launch_error']
    assert len(receipt['tasks']) == count
    for task in receipt['tasks']:
        assert task['status'] == 'success', task
        assert task['launched'] and task['execution_started']
        assert not any(task.get(key) for key in ('error', 'serialization_error', 'publication_error'))
