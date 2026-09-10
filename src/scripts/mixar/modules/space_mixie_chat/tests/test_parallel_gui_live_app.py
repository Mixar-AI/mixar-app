# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real opted-in GUI source submission; no separate worker Blender processes."""
import importlib.util
import json
import os
from pathlib import Path

import pytest


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_live_gui_parallel_sources_and_reopen(tmp_path, monkeypatch):
    bundle = os.environ.get('MIXAR_TEST_PARALLEL_GUI_APP')
    harness = os.environ.get('MIXAR_TEST_QA_HARNESS')
    port = os.environ.get('MIXAR_TEST_QA_PORT')
    if not all((bundle, harness, port)) or os.environ.get('MIXAR_PARALLEL_GUI_NO_GIL') != '1':
        pytest.skip('Requires owned experimental no-GIL GUI and QA harness')
    bundle, harness, port = Path(bundle).resolve(), Path(harness).resolve(), int(port)
    monkeypatch.syspath_prepend(str(harness/'driver'))
    monkeypatch.syspath_prepend(str(harness/'scenarios'))
    lifecycle = _module('_parallel_live_lifecycle', harness/'driver/qa_app.py')
    client = _module('_parallel_live_client', harness/'scenarios/lib.py')
    scenario = _module('_parallel_live_scenario', Path(__file__).with_name('parallel_gui_live_scenario.py'))
    monkeypatch.setenv('BUILD', str(bundle))
    record = lifecycle.start(port, authoring=True)
    (tmp_path/'ownership.json').write_text(json.dumps(record, indent=2)+'\n')
    try:
        qa = client.QA(port)
        qa.wait("any(a.type == 'VIEW_3D' for a in drv.main_window().screen.areas)", timeout=45)
        scenario.run(qa, tmp_path/'gui')
    finally:
        app_log = (Path(record['out'])/'app.log').read_text(errors='replace')
        (tmp_path/'app.log').write_text(app_log)
        stopped = lifecycle.stop(port)
        (tmp_path/'stopped.json').write_text(json.dumps(stopped, indent=2)+'\n')
    assert 'Traceback' not in app_log and 'Main callback failed' not in app_log
    assert 'Legacy RNA entry is excluded' not in app_log
    assert 'Unclassified Main RNA entry is excluded' not in app_log
