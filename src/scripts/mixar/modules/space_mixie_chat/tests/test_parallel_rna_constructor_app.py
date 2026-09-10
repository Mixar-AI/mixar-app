# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Actual RNA constructor admission; requires the separate experimental app."""
import os
import json
from pathlib import Path

import pytest

from test_parallel_node_gui_app import load


@pytest.fixture
def qa(tmp_path, monkeypatch):
    bundle = os.environ.get('MIXAR_TEST_PARALLEL_GUI_APP')
    harness = os.environ.get('MIXAR_TEST_QA_HARNESS')
    port = os.environ.get('MIXAR_TEST_QA_PORT')
    if not all((bundle, harness, port)) or os.environ.get('MIXAR_PARALLEL_GUI_NO_GIL') != '1':
        pytest.skip('Requires the no-GIL GUI runtime and a reserved QA port')
    harness, port = Path(harness).resolve(), int(port)
    monkeypatch.syspath_prepend(str(harness/'driver'))
    monkeypatch.syspath_prepend(str(harness/'scenarios'))
    life = load('_constructor_life', harness/'driver/qa_app.py')
    lib = load('_constructor_client', harness/'scenarios/lib.py')
    monkeypatch.setenv('BUILD', str(Path(bundle).resolve()))
    record = life.start(port, authoring=True)
    (tmp_path/'ownership.json').write_text(json.dumps(record, indent=2))
    try:
        client = lib.QA(port)
        client.wait("any(a.type=='VIEW_3D' for a in drv.main_window().screen.areas)", timeout=45)
        yield client
    finally:
        (tmp_path/'app.log').write_text((Path(record['out'])/'app.log').read_text(errors='replace'))
        (tmp_path/'stopped.json').write_text(json.dumps(life.stop(port), indent=2))


def test_foreign_threads_cannot_copy_or_repoint_rna(qa, tmp_path):
    script = tmp_path / 'constructor_threads.py'
    script.write_text('''
import bpy, sys, threading
from concurrent.futures import ThreadPoolExecutor
assert not sys._is_gil_enabled()
material = bpy.data.materials.new('ConstructorAdmission')
tree = material.node_tree
tree.links.clear()
source = tree.nodes.new('ShaderNodeValue')
target = tree.nodes.new('ShaderNodeMath')
link = tree.links.new(source.outputs[0], target.inputs[0])
alias = bpy.types.bpy_struct(link)
constructor = bpy.types.bpy_struct
new = constructor.__new__
initialize = constructor.__init__
barrier = threading.Barrier(10)

def worker(index):
    barrier.wait(15)
    for operation in (lambda: constructor(link), lambda: new(constructor, link),
                      lambda: initialize(alias, link)):
        try:
            operation()
        except RuntimeError:
            pass
        else:
            raise AssertionError('Foreign thread entered RNA constructor')
    return threading.get_native_id()

with ThreadPoolExecutor(max_workers=10) as executor:
    assert len(set(executor.map(worker, range(10)))) == 10
assert alias.as_pointer() == link.as_pointer()
assert link.to_socket == target.inputs[0]
assert len(tree.links) == 1
bpy.data.materials.remove(material)
result = {'constructor_threads_rejected': 10, 'gil_enabled': sys._is_gil_enabled()}
''')
    result = qa.eval(script.read_text())
    (tmp_path/'verdict.json').write_text(json.dumps(result, indent=2))
    assert result == {'constructor_threads_rejected': 10, 'gil_enabled': False}
