# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Opt-in owned QA launch: normal GUI on the experimental Python ABI.

MIXAR_TEST_PARALLEL_GUI_APP is the .app bundle, MIXAR_TEST_QA_HARNESS the QA
repository, MIXAR_TEST_QA_PORT an explicitly reserved port. No paid turns.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess

import pytest


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parallel_scene_survives_normal_gui_native_edit_undo_and_reopen(tmp_path, monkeypatch):
    bundle = os.environ.get('MIXAR_TEST_PARALLEL_GUI_APP')
    harness = os.environ.get('MIXAR_TEST_QA_HARNESS')
    port = os.environ.get('MIXAR_TEST_QA_PORT')
    if not all((bundle, harness, port)):
        pytest.skip('Set GUI bundle, QA harness and reserved QA port for real GUI validation')
    bundle, harness, port = Path(bundle).resolve(), Path(harness).resolve(), int(port)
    assert (bundle/'Contents/MacOS/Mixar').is_file()
    assert (harness/'driver/qa_app.py').is_file()
    scenario = _module('_parallel_gui_scenario', Path(__file__).with_name('parallel_gui_scenario.py'))
    manifest = tmp_path/'input.json'
    manifest.write_text(json.dumps({'scripts': [
        {'filename': f'gui-fixture-{i}.py', 'source': scenario.PROGRAM.replace('INDEX', str(i))}
        for i in range(10)]}))
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path/'resources'),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path/'history'))
    background = subprocess.run([str(bundle/'Contents/MacOS/Mixar'), '--background',
        '--factory-startup', '--disable-autoexec', '--', '--mixar-parallel-scripts',
        'nogil', str(manifest), str(tmp_path/'batch')], env=env,
        capture_output=True, text=True, timeout=120)
    (tmp_path/'batch.log').write_text(background.stdout+background.stderr)
    assert background.returncode == 0, background.stdout+background.stderr
    monkeypatch.syspath_prepend(str(harness/'driver'))
    monkeypatch.syspath_prepend(str(harness/'scenarios'))
    lifecycle = _module('_parallel_gui_lifecycle', harness/'driver/qa_app.py')
    client = _module('_parallel_gui_client', harness/'scenarios/lib.py')
    monkeypatch.setenv('BUILD', str(bundle))
    record = lifecycle.start(port, authoring=True)
    (tmp_path/'ownership.json').write_text(json.dumps(record, indent=2)+'\n')
    try:
        qa = client.QA(port)
        qa.wait("any(a.type == 'VIEW_3D' for a in drv.main_window().screen.areas)", timeout=45)
        scenario.run(qa, tmp_path/'batch', tmp_path/'gui',
                     expected_gil=os.environ.get('MIXAR_PARALLEL_GUI_NO_GIL') != '1')
        app_log = (Path(record['out'])/'app.log').read_text(errors='replace')
        (tmp_path/'app.log').write_text(app_log)
        assert 'Auth check failed before scheduling a UI result' not in app_log
        assert 'Main callback failed' not in app_log
        assert 'Legacy RNA entry is excluded by parallel batch admission' not in app_log
    finally:
        # Never force-kill or stop another instance. The launcher checks PID
        # AND instance identity; its app log/profile survive for investigation.
        stopped = lifecycle.stop(port)
        (tmp_path/'stopped.json').write_text(json.dumps(stopped, indent=2)+'\n')
