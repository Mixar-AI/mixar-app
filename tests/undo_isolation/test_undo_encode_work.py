# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

import ast
import os
from pathlib import Path
import runpy
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
WRITER = ROOT / "src/source/blender/blenloader/intern"


def test_ordered_worker_publication(tmp_path):
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("Requires C++20")
    binary = tmp_path / "undo_encode_work"
    subprocess.run([compiler, "-std=c++20", "-pthread", "-Wall", "-Werror", "-I", str(WRITER),
                    str(Path(__file__).with_name("undo_encode_work.cc")), "-o", str(binary)],
                   check=True)
    result = subprocess.run([str(binary)], env=dict(os.environ, MIXAR_UNDO_SERIAL="0",
                            MIXAR_UNDO_VERIFY="1"), stderr=subprocess.PIPE, text=True, check=True)
    assert "result=ok" in result.stderr and "fallback=3" in result.stderr
    assert "off_main=4091" in result.stderr
    assert "result=bytes uid=1" in result.stderr  # Injected worker fault.
    # The production path shadows serial reference headers and borrows all
    # matching pins. Verify mode deliberately materializes both for its oracle.
    plain = subprocess.run([str(binary)], env=dict(os.environ, MIXAR_UNDO_SERIAL="0",
                           MIXAR_UNDO_VERIFY="0", MIXAR_UNDO_PROFILE="1"),
                           stderr=subprocess.PIPE, text=True, check=True)
    assert "fragment_hits=9" in plain.stderr
    assert plain.stderr.count("fixture_live_encode_60k") == 5
    assert plain.stderr.count("fixture_internal_pre_60k") == 1
    assert plain.stderr.count("off_main=60000") == 5
    serial = subprocess.run([str(binary)], env=dict(os.environ, MIXAR_UNDO_SERIAL="1",
                            MIXAR_UNDO_VERIFY="1"), stderr=subprocess.PIPE, text=True, check=True)
    assert "result=ok" in serial.stderr and "objects=0 meshes=0" in serial.stderr


def test_writer_hooks():
    writer = (WRITER / "writefile.cc").read_text()
    assert "undo_encode::local_ids(*wd, local_ids_to_write)" in writer
    assert "undo_encode::write_checked(mainvar, compare, current, write_flags)" in writer
    assert "is_undo && !undo_encode::serial_replay" in writer
    shared = writer.split("void BlendWriter::write_shared(", 1)[1]
    assert shared.index("Capture::record") < shared.index("sharing_info->add_user()")
    worker = (WRITER / "write_undo_parallel.hh").read_text()
    assert "BLO_Write_IDBuffer buffer{id, false, false}" in worker
    assert "type->blend_write(&writer, copy, &id)" in worker
    assert "G_MAIN" not in worker
    assert "MIXAR_UNDO_SERIAL" in (WRITER / "write_undo_check.hh").read_text()


def test_linux_replay_compiles():
    scenario = ROOT / "tests/qa/undo_encode_e2e.py"
    tree = ast.parse(scenario.read_text())
    scripts = [node.value.value for node in tree.body if isinstance(node, ast.Assign)
               and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)]
    assert scripts
    for script in scripts:
        compile(script, str(scenario), "exec")


@pytest.mark.parametrize("fault", ["bytes", "no workers", "main only", "serial override", None])
def test_replay_requires_full_byte_and_worker_coverage(tmp_path, monkeypatch, fault):
    module = runpy.run_path(str(ROOT / "tests/qa/undo_encode_e2e.py"))
    monkeypatch.delenv("QA_UNDO_INPUT", raising=False)
    monkeypatch.setenv("QA_SCENARIO_OUT", str(tmp_path))
    monkeypatch.setenv("QA_UNDO_RANDOM_STEPS", "3")

    class Fixture(module["Background"]):
        def eval(self, script):
            if script == module["INVENTORY"]:
                return {"meshes": 4096, "objects": 4096, "texts": 2}
            if script.endswith(module["CREATE"]):
                return True
            assert script.endswith(module["STEP"])
            args = {line.split("=")[0]: ast.literal_eval(line.split("=")[1])
                    for line in script.splitlines()[:4]}
            mode = args["mode"]
            serial = mode == "serial" and fault != "serial override"
            count = 0 if serial or fault == "no workers" else 4096
            result = "profile" if mode != "verify" else "ok"
            if args["group"] == "texts" and fault == "bytes":
                result = fault
            record = dict(result=result, objects=count, meshes=count, collections=0,
                          off_main=0 if fault == "main only" else count)
            return dict(**args, pushed=True, records=[record])

    if fault:
        with pytest.raises(AssertionError):
            module["run"](Fixture())
    else:
        assert module["run"](Fixture())["pushes"] == 17
