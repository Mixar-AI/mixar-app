# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""Use blocked workers and a manual main-loop timer. No network or Blender required."""
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.paint.procedural_materials import material_registry as registry
from mixar.modules.paint.procedural_materials import matgen_client, matgen_fetcher as fetcher


def material(key):
    return registry.ProceduralMaterial(key, key, "test", thumbnail_url=f"https://qa.invalid/{key}")


@pytest.fixture
def scripts(monkeypatch, tmp_path):
    folder = tmp_path / "scripts"
    monkeypatch.setattr(registry, "_get_cache_dir", lambda: str(folder))
    monkeypatch.setattr(registry, "_get_base_url", lambda: "https://qa.invalid")
    monkeypatch.setattr(registry, "_get_auth_token", lambda: "qa")
    monkeypatch.setattr(registry, "_registry", registry.MaterialRegistry())
    monkeypatch.setattr(matgen_client, "fetch_script_blocking", Mock(return_value="QA script"))
    yield folder
    fetcher.stop_script_loads()


def test_worker_resolves_credentials_and_io_but_does_not_touch_registry(scripts, monkeypatch):
    calls = []

    def token():
        calls.append(threading.current_thread())
        return "qa"

    monkeypatch.setattr(registry, "_get_auth_token", token)
    stone = material("stone")
    assert fetcher.start_script_load(stone).result(timeout=3) == "QA script"
    assert len(calls) == 1 and calls[0] is not threading.main_thread()
    assert stone.script is None
    assert (scripts / "stone.py").read_text() == "QA script"
    assert fetcher.start_script_load(stone).result(timeout=3) == "QA script"
    stone.script_path = str(scripts / "local.py")
    Path(stone.script_path).write_text("local script", encoding="utf-8")
    assert fetcher.start_script_load(stone).result(timeout=3) == "local script"
    assert len(calls) == 1
    matgen_client.fetch_script_blocking.assert_called_once()


def test_missing_credentials_do_not_start_a_request(scripts, monkeypatch):
    monkeypatch.setattr(registry, "_get_auth_token", lambda: "")
    assert fetcher.start_script_load(material("oak")).result(timeout=3) is None
    assert not scripts.exists()
    matgen_client.fetch_script_blocking.assert_not_called()


def test_cache_failure_keeps_last_complete_copy(scripts, monkeypatch):
    path = scripts / "map.png"
    fetcher.write_cache(path, b"first")
    monkeypatch.setattr(fetcher.os, "replace", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        fetcher.write_cache(path, b"second")
    assert list(scripts.iterdir()) == [path]
    assert path.read_bytes() == b"first"
    assert fetcher.start_script_load(material("oak")).result(timeout=3) == "QA script"


def test_programmatic_add_returns_finished_group_and_reuses_it(scripts, monkeypatch):
    stone = material("stone")
    registry.register_material(stone)
    group = object()
    bpy = Mock()
    bpy.data.node_groups.get.return_value = None
    monkeypatch.setattr(registry, "bpy", bpy)
    execute = Mock(return_value=group)
    monkeypatch.setattr(registry.get_registry(), "_execute_material_script", execute)
    assert registry.get_node_group_blocking("stone") is group
    assert stone.script == "QA script"
    bpy.data.node_groups.get.return_value = group
    assert registry.get_node_group_blocking("stone") is group
    matgen_client.fetch_script_blocking.assert_called_once()
    execute.assert_called_once_with(stone)


class Icons(dict):
    def load(self, key, path, kind):
        assert threading.current_thread() is threading.main_thread()
        assert kind == "IMAGE"
        data = Path(path).read_bytes()
        if data == b"truncated":
            raise ValueError("bad image")
        self[key] = SimpleNamespace(icon_id=31, data=data)


@pytest.fixture
def thumbnails(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "bpy.utils.previews", Mock())
    from mixar.modules.paint.ui.utils import material_preview_manager as module

    bpy = Mock()
    bpy.utils.previews.new.side_effect = Icons
    bpy.utils.user_resource.return_value = str(tmp_path)
    areas = [Mock(type=t) for t in ("MIXAR_LAYERS", "BAKING", "VIEW_3D")]
    window = SimpleNamespace(screen=SimpleNamespace(areas=areas))
    bpy.context.window_manager.windows = [window]
    monkeypatch.setattr(module, "bpy", bpy)
    module.clear_previews()
    yield module, areas
    module.clear_previews()


def drain(module):
    deadline = time.monotonic() + 5
    while module._drain() is not None:
        assert time.monotonic() < deadline
        time.sleep(0.005)


def test_many_redraws_share_three_workers_and_one_main_timer(thumbnails, monkeypatch):
    module, areas = thumbnails
    release, saturated = threading.Event(), threading.Event()
    calls = []
    lock = threading.Lock()

    def get(url, timeout):
        assert threading.current_thread() is not threading.main_thread()
        with lock:
            calls.append(url)
            if len(calls) == 3:
                saturated.set()
        assert release.wait(5)
        return SimpleNamespace(status_code=200, content=b"valid")

    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(get=get))
    mats = [material(str(i)) for i in range(16)]
    try:
        for _ in range(4):
            for mat in mats:
                assert module.load_material_preview(mat) == 0
        assert saturated.wait(3) and len(calls) == 3
        module.bpy.app.timers.register.assert_called_once()
        assert module._drain() > 0
        assert not module.get_preview_collection()
    finally:
        release.set()
    module._pool.shutdown(wait=True, cancel_futures=False)
    # Complete the batch together and check that unrelated views stay idle.
    monkeypatch.setattr(module, "_BATCH_SECONDS", 1)
    drain(module)
    assert len(calls) == len(set(calls)) == len(mats)
    assert all(module.load_material_preview(mat) == 31 for mat in mats)
    for area in areas[:2]:
        area.tag_redraw.assert_called_once()
    areas[2].tag_redraw.assert_not_called()


def test_repair_bad_cache_and_back_off_on_http_error(thumbnails, monkeypatch, tmp_path):
    module, _ = thumbnails
    get = Mock(side_effect=[
        SimpleNamespace(status_code=200, content=b"fresh"),
        SimpleNamespace(status_code=503),
    ])
    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(get=get))
    (tmp_path / "stone.png").write_bytes(b"truncated")
    stone, oak = material("stone"), material("oak")
    module.load_material_preview(stone)
    drain(module)
    assert module.get_preview_collection()["stone"].data == b"fresh"
    assert (tmp_path / "stone.png").read_bytes() == b"fresh"
    module.load_material_preview(oak)
    drain(module)
    for _ in range(5):
        assert module.load_material_preview(oak) == 0
    assert not module._pending and get.call_count == 2
    assert not (tmp_path / "oak.png").exists()


def test_clear_detaches_late_completions(thumbnails, monkeypatch):
    module, _ = thumbnails
    entered, release = threading.Event(), threading.Event()

    def get(url, timeout):
        entered.set()
        assert release.wait(5)
        return SimpleNamespace(status_code=200, content=b"late")

    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(get=get))
    module.load_material_preview(material("stone"))
    pool = module._pool
    try:
        assert entered.wait(3)
        module.clear_previews()
        assert not module._pending
        assert module._preview_collection is None
    finally:
        release.set()
        pool.shutdown(wait=True)
    assert module._drain() is None
    assert module._preview_collection is None
