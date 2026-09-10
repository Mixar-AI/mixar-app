# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Owned no-GIL GUI, real JSON-RPC dispatcher, no external server submission."""
import importlib.util
import json
import os
from pathlib import Path
import pytest


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parallel_rpc_gui(tmp_path, monkeypatch):
    bundle = os.environ.get('MIXAR_TEST_PARALLEL_GUI_APP')
    harness = os.environ.get('MIXAR_TEST_QA_HARNESS')
    port = os.environ.get('MIXAR_TEST_QA_PORT')
    if not all((bundle, harness, port)) or os.environ.get('MIXAR_PARALLEL_GUI_NO_GIL') != '1':
        pytest.skip('Requires experimental GUI, harness and reserved port')
    harness, port = Path(harness).resolve(), int(port)
    monkeypatch.syspath_prepend(str(harness/'driver'))
    monkeypatch.syspath_prepend(str(harness/'scenarios'))
    life = load('_rpc_qa_lifecycle', harness/'driver/qa_app.py')
    lib = load('_rpc_qa_client', harness/'scenarios/lib.py')
    scenario = load('_rpc_gui_scenario', Path(__file__).with_name('parallel_rpc_gui_scenario.py'))
    monkeypatch.setenv('BUILD', str(Path(bundle).resolve()))
    record = life.start(port, authoring=True)
    (tmp_path/'ownership.json').write_text(json.dumps(record, indent=2)+'\n')
    try:
        qa = lib.QA(port)
        qa.wait("any(a.type == 'VIEW_3D' for a in drv.main_window().screen.areas)", timeout=45)
        qa.wait("hasattr(bpy.context.scene, 'mixie_session_id') and hasattr(bpy.context.scene, 'mixie_chat_state')", timeout=45)
        scenario.run(qa, tmp_path/'gui')
    finally:
        log = (Path(record['out'])/'app.log').read_text(errors='replace')
        (tmp_path/'app.log').write_text(log)
        (tmp_path/'stopped.json').write_text(json.dumps(life.stop(port), indent=2)+'\n')
    assert 'Traceback' not in log and 'Main callback failed' not in log
    assert 'Mixar UI update error' not in log and 'Legacy RNA entry is excluded' not in log
