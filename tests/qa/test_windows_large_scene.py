# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the external runners without opening a desktop application."""
from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

import qa_child
import windows_graph_oracles_e2e as graph
import windows_large_scene_bench_e2e as bench
import windows_qa as qa
import windows_snapshot_files_e2e as files
import windows_undo_oracles_e2e as undo


def test_console_sibling(tmp_path, monkeypatch):
    app = tmp_path / "混合 app"
    app.mkdir()
    binary = app / "mixar.exe"
    binary.touch()
    client = Mock()
    client.eval.return_value = str(app / "mixar-launcher.exe")
    monkeypatch.setattr(qa, "harness", lambda: client)
    assert qa.binary() == str(binary)
    client.eval.assert_called_once_with("result = bpy.app.binary_path")


def test_child_stream_and_timeout(tmp_path):
    env = dict(os.environ, QA_ORACLE_LOGS=str(tmp_path), PYTHONIOENCODING="utf-8")
    command = [sys.executable, "-c"]
    data = qa_child.captured(command + ["import sys; print('東京'); print('native',file=sys.stderr)"],
                             env, "one", timeout=10)
    assert "東京" in data.stdout and "native" in data.stdout
    assert (tmp_path / "one.log").read_bytes().decode("utf-8") == data.stdout
    with pytest.raises(RuntimeError, match="empty output"):
        qa_child.captured(command + ["pass"], env, "two", timeout=10)
    with pytest.raises(subprocess.TimeoutExpired):
        with qa_child.owned(command + ["import time; time.sleep(30)"]) as proc:
            proc.wait(timeout=.1)
    assert proc.poll() is not None


def test_graph_cli_isolated_and_strict(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(graph, "binary", lambda: "app with spaces")
    monkeypatch.setattr(graph, "HERE", tmp_path)
    monkeypatch.setenv("QA_SCENARIO_OUT", str(tmp_path))
    monkeypatch.setenv("MIXAR_QA_PORT", "12345")
    script = """
import os, sys
assert sys.argv[1:3] == ["--binary", "app with spaces"]
assert "MIXAR_QA_PORT" not in os.environ
print(os.environ["MIXAR_USER_RESOURCES"])
print(" ".join(sys.argv[3:]))
if "--windowed" in sys.argv:
    print("PASS all evaluated snapshots match forced full")
elif "--walk" in sys.argv:
    for i in range(22):
        print(f"detail-{i}")
else:
    print("PATCH_DONE")
"""
    for name in ("graph_patch_e2e.py", "sparse_eval_e2e.py"):
        (tmp_path / name).write_text(script, encoding="utf-8")
    assert graph.main() == 1
    output = capsys.readouterr().out
    assert output.count("detail-") == 15
    assert "FAIL walk" in output and "PASS sparse" in output
    logs = list(tmp_path.glob("graph-*/*/app.log"))
    lines = [p.read_text(encoding="utf-8").splitlines() for p in logs]
    roots = {row[0] for row in lines}
    assert len(roots) == 4 and not any(Path(p).exists() for p in roots)
    assert {row[1] for row in lines} == {" ".join(args[1:]) for args in graph.CASES.values()}


def test_private_undo_ownership(monkeypatch):
    client = Mock()
    client.cmd.return_value = 999
    monkeypatch.setattr(undo, "harness", lambda port: client)
    with pytest.raises(RuntimeError, match="unrelated"):
        undo.wait_server(NS(poll=lambda: None, pid=111), 5000)
    assert client.cmd.call_count == 1


@pytest.mark.parametrize("mode", ["review", "inventory", "sequences"])
def test_undo_rpc_invokes_real_entrypoint_and_restores_argv(mode, tmp_path, monkeypatch):
    import runpy
    window = object()
    callbacks, args = [], []
    monkeypatch.setattr(runpy, "run_path", lambda *a, **kw: args.append(sys.argv.copy()))
    bpy = NS(app=NS(timers=NS(register=lambda fn, **kw: callbacks.append(fn))),
             context=NS(window_manager=NS(mixar_per_tab_undo=True),
                        preferences=NS(view=NS()), temp_override=lambda **kw: nullcontext()),
             ops=NS(wm=NS(quit_blender=Mock())))
    old = sys.argv
    folder = tmp_path / mode
    exec(undo.schedule(folder), dict(bpy=bpy, drv=NS(main_window=lambda: window)))
    callbacks[0]()
    assert sys.argv is old and Path(args[0][0]).name == "undo_coverage_e2e.py"
    assert args[0][1:] == ["--", "--" + mode, "--objects", "512", "--seed", "9051", "--out", str(folder)]
    bpy.ops.wm.quit_blender.assert_called_once()


@pytest.mark.parametrize("bad", ["", "UNDO_USERS errors=0",
                                 "UNDO_USERS errors=0\nUNDO_LINKS result=missing",
                                 "UNDO_USERS errors=11\nUNDO_USERS errors=0",
                                 "UNDO_USERS errors=0 MIXAR_UNDO_ENCODE result=detached"])
def test_log_requires_native_evidence(tmp_path, bad):
    path = tmp_path / "app.log"
    prefix = "MIXAR_UNDO_ENCODE result=ok uid=1\nQA_UNDO_COMPLETE\n"
    path.write_text(prefix + bad, encoding="utf-8")
    with pytest.raises(RuntimeError):
        undo.validate(path)
    path.write_text(prefix + "UNDO_USERS errors=0\nUNDO_LINKS result=ok owners=1\n", encoding="utf-8")
    undo.validate(path)


def test_cuda_skip_does_not_hide_other_errors(tmp_path):
    data = dict(rows=[], failures=[])
    for n in (1, 2):
        root = tmp_path / f"{n:02d}-mixar-input"
        root.mkdir()
        log = root / "app.log"
        log.write_text("bench_actions.py\nAssertionError: no CUDA device\n", encoding="utf-8")
        data["failures"].append(f"{root.name} invalid (app exited with 2)")
    assert "CUDA" in bench.cuda_skip(tmp_path, data)
    log.write_text("bench_actions.py\nAssertionError: mouse delivery", encoding="utf-8")
    assert bench.cuda_skip(tmp_path, data) is None


def test_repeats_and_isolated_cuda(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(bench, "binary", lambda: "mixar.exe")
    monkeypatch.setenv("QA_SCENARIO_OUT", str(tmp_path))
    monkeypatch.setattr(bench, "missing_kernels", lambda exe: False)

    def fake(exe, out, cases, *opts):
        calls.append((cases, opts))
        summary = {c: {"mixar": dict.fromkeys(bench.METRICS, 9.25) | {"runs": 2}} for c in cases}
        if "mouse_move" in cases:
            assert cases == ["mouse_move"]
            return dict(failures=["CUDA"], summary={})
        return dict(failures=[], scene="fixture.blend", summary=summary)

    monkeypatch.setattr(bench, "run", fake)
    monkeypatch.setattr(bench, "cuda_skip", lambda *args: "no CUDA device")
    assert bench.main() == 0
    output = capsys.readouterr().out
    assert "SKIP mouse_move" in output and all(case in output for case in bench.MAIN)
    assert calls == [(bench.MAIN, ("--objects", "30000")),
                     (["mouse_move"], ("--scene", "fixture.blend", "--rendered"))]
    assert bench.table({"idle": {"mixar": {"runs": 1}}}, None)


def test_snapshot_checksum_and_embedded_programs():
    for script in (files.BUILD, files.OVERLAP, files.AUTOSAVE, files.LOCKED):
        compile(files.COMMON + script, "eval", "exec")
    items = [NS(name=f"Probe{i:05}", location=(0, i, 0), rotation_euler=(0, 0, 0),
                scale=(1, 1, 1)) for i in range(10000)]
    ns = dict(bpy=NS(data=NS(objects=items)), drv=NS(main_window=lambda: NS(scene=NS(objects=items))))
    exec("import hashlib, struct\ndef signature():" +
         files.COMMON.split("def signature():")[1].split("def change")[0], ns)
    original = ns["signature"]()
    items.reverse()
    assert original == ns["signature"]()
    items[0].location = (0, 0, 1)
    assert original != ns["signature"]()
    items.pop()
    with pytest.raises(AssertionError):
        ns["signature"]()


def test_windows_save_guard_before_publication():
    src = qa.HERE.parents[1] / "src/source/blender"
    wm = (src / "windowmanager/intern/wm_files.cc").read_text(encoding="utf-8")
    save = wm.split("static bool wm_file_write(")[1].split("BLO_write_file(")[0]
    assert save.index("CreateFileW(") < save.index("CloseHandle(probe)") < save.index("if (!writable)")
    assert "FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE" in save
    assert "GetLastError() == ERROR_SHARING_VIOLATION" in save
    writer = (src / "blenloader/intern/writefile.cc").read_text(encoding="utf-8")
    assert writer.index("!ww.close()") < writer.index("BLI_delete(tempname, false, false)")
    assert "remove(tempname)" not in writer


def test_win32_owned_job_and_handle_cleanup(monkeypatch, tmp_path):
    kernel = Mock()
    kernel.CreateJobObjectW.return_value = 0x100000001
    kernel.CreateFileW.return_value = 0x100000002
    monkeypatch.setattr(qa_child.ctypes, "WinDLL", lambda *_a, **_kw: kernel, raising=False)
    proc = Mock(_handle=0x100000003)
    proc.poll.return_value = None
    monkeypatch.setattr(qa_child, "os", NS(name="nt"))
    monkeypatch.setattr(qa_child, "subprocess", NS(Popen=lambda *a, **kw: proc, DEVNULL=-3,
                                                   CREATE_NO_WINDOW=0x08000000))
    with pytest.raises(subprocess.TimeoutExpired):
        with qa_child.owned(["fixture"]):
            raise subprocess.TimeoutExpired("fixture", 10)
    kernel.AssignProcessToJobObject.assert_called_once_with(0x100000001, proc._handle)
    kernel.TerminateJobObject.assert_called_once_with(0x100000001, 1)
    kernel.CloseHandle.assert_called_once_with(0x100000001)
    proc.wait.assert_called_once_with(timeout=15)
    path = tmp_path / "東京 café.mixar"
    with pytest.raises(ValueError):
        with files.held(path):
            raise ValueError
    kernel.CreateFileW.assert_called_once_with(str(path), 0x80000000, 3, None, 3, 0, None)
    kernel.CloseHandle.assert_called_with(0x100000002)


def test_kernel_inventory(tmp_path):
    exe = tmp_path / "mixar.exe"
    lib = tmp_path / "5.3/scripts/addons_core/cycles/lib"
    assert not bench.missing_kernels(exe)  # Unknown layout must attempt the actual replay.
    lib.mkdir(parents=True)
    assert bench.missing_kernels(exe)
    (lib / "kernel_sm_75.cubin.zst").touch()
    assert not bench.missing_kernels(exe)


def test_snapshot_failure_restores_preferences(monkeypatch):
    calls = []

    def evaluate(code):
        compile(code, "eval", "exec")
        calls.append(code)
        if len(calls) == 1:
            return ["original", 2, True]

    monkeypatch.setattr(files, "harness", lambda: NS(eval=evaluate))

    def failed(qa, root):
        assert root.is_dir()
        raise RuntimeError("save failed")

    monkeypatch.setattr(files, "exercise", failed)
    with pytest.raises(RuntimeError, match="save failed"):
        files.main()
    assert "['original', 2, True]" in calls[-2]
    assert "read_homefile" in calls[-1]


@pytest.mark.parametrize("latency,exit_code", [(10, 0), (900, 1)])
@pytest.mark.parametrize("snapshots", [False, True])
def test_render_priority_runner(tmp_path, monkeypatch, capsys, latency, exit_code, snapshots):
    """Compile the submitted code and check that an inner timing fails the run."""
    import runpy

    here = Path(__file__).parent
    monkeypatch.setenv("QA_HARNESS", str(tmp_path))
    monkeypatch.setenv("QA_SCENARIO_OUT", str(tmp_path))
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setitem(sys.modules, "lib", NS(QA=object, ensure_scenes_drawer=lambda qa: True))
    scene = runpy.run_path(str(here / "large_scene_chat_e2e.py"))
    monkeypatch.setitem(sys.modules, "large_scene_chat_e2e", NS(BUILD=scene["BUILD"]))
    script = runpy.run_path(str(here / "render_priority_e2e.py"))
    client = Mock()

    def evaluate(code):
        compile(code, "<qa>", "exec")
        if "importlib.util.find_spec" in code:
            return snapshots
        if code == script["SETUP"]:
            assert "range(30000 // 60)" in code
            return [30000, "VULKAN"]
        if code.endswith(script["DURING" if snapshots else "PLAIN_DURING"]):
            return [["Thread.start 1", latency, 200]]
        if code.endswith("samples[-1]"):
            return [100, 1]
        if code.startswith("result = max("):
            assert "108" in code
            return 17
        return []

    client.eval.side_effect = evaluate
    client.snap.side_effect = lambda path: Path(path).write_bytes(b"capture")
    namespace = script["main"].__globals__
    namespace.update(Client=lambda: client, time=NS(monotonic=lambda: 0, sleep=lambda seconds: None))
    assert script["main"]() == exit_code
    output = capsys.readouterr().out
    assert "2.00 samples/s" in output
    assert ("FAIL Thread.start 1" in output) == bool(exit_code)
    client.click.assert_called_once_with(text="Stop this job")
    client.eval.assert_called_with(script["CLEANUP"])
