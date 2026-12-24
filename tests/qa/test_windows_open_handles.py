# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay the handle probe against synthetic snapshots without opening a window."""
import ctypes as c
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from large_scene import run
import windows_open_handles_e2e as probe
import windows_qa


def test_process_snapshot_retry_and_layout():
    sizes = []

    def query(process, kind, buffer, size, needed):
        assert process == probe.CURRENT and kind == 51
        sizes.append(size)
        if size < 4096:
            needed._obj.value = 4096
            return -1073741820  # STATUS_INFO_LENGTH_MISMATCH
        words = (c.c_size_t * 5).from_buffer(buffer)
        words[0], words[2] = 1, 0x1234
        c.c_uint32.from_buffer(buffer, c.sizeof(words) + 4).value = 7
        return 0

    data = probe.query(query, probe.CURRENT, probe.PROCESS_HANDLE_INFORMATION, 128)
    row, = probe.entries(data)
    assert (row.handle, row.index) == (0x1234, 7)
    assert sizes == [128, 4096]
    c.c_size_t.from_buffer(data).value = 9999
    with pytest.raises(ValueError):
        probe.entries(data)


def test_type_only_and_disk_only():
    census = probe.Census.__new__(probe.Census)
    closed = []
    paths = []
    handles = {4: "File", 8: "File", 12: "Thread", 16: "Thread", 20: "Event", 24: "File"}

    def snapshot(process, kind, buffer, size, needed):
        c.c_size_t.from_buffer(buffer).value = len(handles)
        for row, (handle, name) in zip(probe.entries(buffer), handles.items()):
            row.handle = handle
            row.index = list(handles.values()).index(name) + 1
        return 0

    def object_info(handle, kind, buffer, size, needed):
        assert kind == 2 or handles[handle] == "Event"  # A name query blocks on a pipe.
        msg = probe.UnicodeString.from_buffer(buffer)
        value = handles[handle % 100] if kind == 2 else "Local fixture"
        msg.length = len(value) * 2
        msg.buffer = c.addressof(buffer) + 64
        c.memmove(msg.buffer, c.create_unicode_buffer(value), len(value) * c.sizeof(c.c_wchar))
        return 0

    def duplicate(source, handle, dest, copy, access, inherit, flags):
        assert handle != 8  # A pipe.
        copy._obj.value = handle + 100
        return True

    def path(handle, buf, length, flags):
        paths.append(handle)
        buf.value = "fixture.mixar"
        return len(buf.value)

    census.snapshot, census.object_info = snapshot, object_info
    census.duplicate, census.close = duplicate, lambda handle: closed.append(handle) or True
    census.file_type = lambda h: 3 if h in (8, 124) else 1  # Slot 24 was reused by a pipe.
    census.path = path
    census.wait = lambda h, timeout: 0 if h == 112 and timeout == 0 else 258
    census.thread_id = lambda h: h + 1
    sample = census.sample(8)
    assert sample["counts"] == {"File": 3, "Thread": 2, "Event": 1}
    assert sample["threads"] == {"0xc": {"id": 113, "state": "exited"},
                                 "0x10": {"id": 117, "state": "running"}}
    assert sample["objects"] == {"Event access=0x0 Local fixture": 1}
    assert paths == [104] and sample["files"]["fixture.mixar"] == 1
    assert closed == [104, 112, 116, 124]


def test_remove_only_mixar_load_callbacks():
    def mixar():
        pass

    def stock():
        pass

    mixar.__module__ = "mixar.bootstrap.example"
    stock.__module__ = "mixar_other"
    handlers = SimpleNamespace(load_pre=[stock, mixar], load_post=[mixar], undo_post=[mixar])
    assert len(probe.mixar_handlers(handlers)) == 2
    assert len(probe.mixar_handlers(handlers, ("mixar",))) == 2
    assert handlers.load_pre == [stock] and not handlers.load_post
    assert handlers.undo_post == [mixar]


@pytest.mark.parametrize("growth, expected", [(40, 0), (41, 1), (None, 1)])
def test_threshold_and_all_variants(tmp_path, monkeypatch, capsys, growth, expected):
    monkeypatch.setenv("QA_SCENARIO_OUT", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(windows_qa, "binary", lambda: sys.executable)
    seen = []

    def launch(root, mode, command, timeout, gpu=False):
        assert "--offline-mode" in command and "--factory-startup" in command
        if mode == "bare":
            root.mkdir(parents=True)
            (root.parent / "fixture.blend").write_bytes(b"fixture")
            return
        variant, scene, result = command[-3:]
        assert Path(scene).suffix == ".mixar" and Path(scene).is_file()
        assert ("--background" in command) == (variant == "background")
        seen.append(variant)
        extra = growth if variant == "normal" else 32
        if extra is None:
            return
        samples = [dict(opened=i, total=n, files={}, counts={"Event": n}, threads={})
                   for i, n in [(0, 5), (8, 200), (24, 200 + extra)]]
        Path(result).write_text(json.dumps(dict(variant=variant, samples=samples, pid=9,
                                                totals=[200] * 25, handlers=[])))

    monkeypatch.setattr(run, "launch", launch)
    assert probe.main([]) == expected
    assert seen == list(probe.VARIANTS)
    assert "+2.0000" in capsys.readouterr().out


def test_window_only_variants_read_no_file(tmp_path, monkeypatch):
    toggles = []
    monkeypatch.setitem(probe.WINDOW_ONLY, "minimise_chat", lambda bpy, scene: iter([toggles.append(1)]))
    monkeypatch.setitem(sys.modules, "bench_driver", SimpleNamespace(check_mode=lambda mode: None))
    monkeypatch.setitem(sys.modules, "bootstrap", SimpleNamespace(_ui_loading_complete=True))
    monkeypatch.setitem(sys.modules, "mixar.modules.space_mixie_chat.ui.operators.auth_ops",
                        SimpleNamespace(benchmark_offline=True))
    monkeypatch.setattr(sys, "large_scene_mode", "mixar", raising=False)
    monkeypatch.setattr(probe, "Census", lambda: SimpleNamespace(
        sample=lambda i: i, total=lambda: len(toggles)))
    callback = lambda: None
    callback.__module__ = "mixar.example"
    bpy = SimpleNamespace(app=SimpleNamespace(background=False, handlers=SimpleNamespace(
        load_pre=[callback], load_post=[])))
    result = tmp_path / "result.json"
    list(probe.sequence(bpy, "minimise_chat", tmp_path / "unused.mixar", result))
    record = json.loads(result.read_text())
    assert record["samples"] == [0, 8, 24] and len(record["totals"]) == 25


def test_skip_without_harness(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert probe.main([]) == 0
    assert "SKIP" in capsys.readouterr().out


@pytest.mark.parametrize("variant", [*(v for v in probe.VARIANTS if v not in probe.WINDOW_ONLY), "noop"])
def test_open_sequence(tmp_path, monkeypatch, variant):
    scene = (tmp_path / "fixture.mixar").resolve()
    result = tmp_path / "result.json"
    obj = SimpleNamespace(location=SimpleNamespace(x=0))
    data = SimpleNamespace(filepath="", objects={"Bench000000": obj})
    calls = []

    def callback():
        pass

    callback.__module__ = "mixar.bootstrap.example"
    handlers = SimpleNamespace(load_pre=[callback], load_post=[callback])
    app = SimpleNamespace(background=variant == "background", handlers=handlers)

    def read(filepath, load_ui=False, use_scripts=False):
        assert not load_ui and not use_scripts and Path(filepath) == scene
        assert bool(handlers.load_pre) == bool(handlers.load_post) == (variant != "without_handlers")
        assert obj.location.x == int(bool(calls))
        calls.append(filepath)
        data.filepath = filepath
        if variant != "noop":
            obj.location.x = 0
        if variant == "without_handlers":
            handlers.load_pre.append(callback)
        return {"FINISHED"}

    bpy = SimpleNamespace(data=data, app=app, ops=SimpleNamespace(wm=SimpleNamespace(open_mainfile=read)))
    driver = SimpleNamespace(check_mode=lambda mode: None, open_file=lambda path, full: read(path))
    monkeypatch.setitem(sys.modules, "bench_driver", driver)
    monkeypatch.setitem(sys.modules, "bootstrap", SimpleNamespace(_ui_loading_complete=True))
    monkeypatch.setitem(sys.modules, "mixar.modules.space_mixie_chat.ui.operators.auth_ops",
                        SimpleNamespace(benchmark_offline=True))
    monkeypatch.setattr(sys, "large_scene_mode", "mixar", raising=False)
    monkeypatch.setattr(probe, "Census", lambda: SimpleNamespace(
        sample=lambda i: (i, len(calls)), total=lambda: len(calls)))
    steps = probe.sequence(bpy, variant, scene, result)
    if variant == "noop":
        with pytest.raises(RuntimeError, match="not restored on open 2"):
            list(steps)
        assert not result.exists()
        return
    delays = list(steps)
    assert len(calls) == 24
    assert bool(delays) != app.background
    record = json.loads(result.read_text())
    assert record["samples"] == [[0, 0], [8, 8], [24, 24]]
    assert record["totals"] == list(range(25))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows handle table")
def test_native_census_disk_and_exited_thread(tmp_path):
    from threading import Thread

    census = probe.Census()
    target = probe.HANDLE()

    def retain_thread():
        # GetCurrentThread pseudo-handle duplicated from inside the worker.
        census.duplicate(probe.CURRENT, probe.HANDLE(-2), probe.CURRENT, c.byref(target),
                         0, False, probe.DUPLICATE_SAME_ACCESS)

    worker = Thread(target=retain_thread)
    worker.start()
    worker.join()
    assert target.value
    try:
        assert census.wait(target, 1000) == 0
        with (tmp_path / "handle-probe.tmp").open("w+b"):
            sample = census.sample(0)
            assert sample["threads"][hex(target.value)]["state"] == "exited"
            assert any(path.endswith("handle-probe.tmp") for path in sample["files"])
    finally:
        census.close(target)
