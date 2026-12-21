# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Cold Metal selection is worker-local, per preview, and only for Auto."""

import os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from mixar.modules.common.render_worker import memory, metal_cache, snapshot, supervisor, worker_jobs
from mixar.modules.space_mixie_chat.core import preview_render, render_device


@pytest.fixture
def metal(monkeypatch, tmp_path):
    device = NS(name="Apple M4 Pro (GPU - 20 cores)", type="METAL", id="a", use=True)
    prefs = NS(compute_device_type="METAL", devices=[device])
    monkeypatch.setattr(render_device, "_cycles_preferences", lambda: prefs)
    monkeypatch.setattr(render_device, "_discovered_devices", {"METAL": {"a"}})
    monkeypatch.setattr(metal_cache, "sys", NS(platform="darwin"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(worker_jobs, "bpy", MagicMock())
    monkeypatch.setattr(worker_jobs, "render_preview", lambda *a, **kw: kw)
    return prefs


def _run(params, **options):
    return worker_jobs._run_preview(dict(params=params, **options), object(), object())


@pytest.mark.parametrize("settings", [{"inspection": {}}, {"inspection": {"shading": "material"}},
                                      {"engine": "cycles"}, {"engine": "auto"}])
def test_auto_preview_rechecks_once_another_render_fills_the_cache(metal, tmp_path, settings):
    params = dict(settings, use_gpu=True)
    assert _run(params, auto_device=True) == dict(params, use_gpu=False)
    assert params["use_gpu"] is True
    folder = tmp_path / "cycles/kernels/Apple_M4_Pro/integrator_shade_surface/PSO_GENERIC"
    folder.mkdir(parents=True)
    (folder / "partial.tmp").touch()
    assert _run(params, auto_device=True)["use_gpu"] is False
    (folder / "kernel.bin").touch()
    assert _run(params, auto_device=True) == params


def test_home_fallback_and_unreadable_cache(metal, tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_CACHE_HOME")
    calls = []

    def cannot_read(directory):
        calls.append(Path(directory))
        raise PermissionError()

    monkeypatch.setattr(metal_cache, "os", NS(environ=os.environ, path=os.path, scandir=cannot_read))
    assert _run({"engine": "cycles", "use_gpu": True}, auto_device=True)["use_gpu"] is True
    assert calls == [tmp_path / ".cache/cycles/kernels/Apple_M4_Pro/integrator_shade_surface/PSO_GENERIC"]


def test_never_probes_for_legacy_or_explicit_jobs_and_other_devices(metal, monkeypatch):
    def forbidden(*a):
        raise AssertionError("unexpected filesystem probe")

    monkeypatch.setattr(metal_cache, "_missing_surface", forbidden)
    params = {"engine": "cycles", "use_gpu": True}
    assert _run(params) == params
    assert _run(params, auto_device=False) == params
    for change in ({"use_gpu": False}, {"inspection": {"shading": "solid"}}, {"engine": "eevee"}):
        request = dict(params, **change)
        assert _run(request, auto_device=True) == request
    metal.devices[0].id = "stale"
    assert _run(params, auto_device=True) == params
    metal.devices[0].id = "a"
    metal.compute_device_type = "CUDA"
    assert _run(params, auto_device=True) == params
    metal.compute_device_type = "METAL"
    monkeypatch.setattr(metal_cache, "sys", NS(platform="linux"))
    assert _run(params, auto_device=True) == params


@pytest.mark.parametrize("choice", ["AUTO", "GPU", "CPU"])
def test_live_preference_travels_separately_from_gpu_enablement(metal, monkeypatch, choice):
    submit = MagicMock(return_value="job")
    monkeypatch.setattr(supervisor, "available", lambda: True)
    monkeypatch.setattr(supervisor, "submit", submit)
    monkeypatch.setattr(memory, "worker_fits", lambda kind: True)
    monkeypatch.setattr(render_device, "preference", lambda: choice)
    monkeypatch.setattr(preview_render, "_job", None)
    monkeypatch.setattr(preview_render, "_last_worker", {})
    monkeypatch.setattr(preview_render, "_jobs_dir", lambda: "unused")
    monkeypatch.setattr(snapshot, "acquire", lambda record: None)
    monkeypatch.setattr(snapshot, "write_or_reuse", lambda *a, **kw: {
        "path": "unused", "images": "", "bytes": 0, "reused": False, "save_s": 0,
        "images_s": 0, "image_count": 0})
    scene = NS(name="Scene", render=NS(engine="BLENDER_WORKBENCH", resolution_x=10, resolution_y=10))
    preview_render._start_worker(NS(), "key", scene, "session", {"engine": "cycles"})
    message = submit.call_args.args[1]
    assert message["auto_device"] is (choice == "AUTO")
    assert message["params"]["use_gpu"] is (choice != "CPU")
    assert worker_jobs._run_preview(message, scene, None)["use_gpu"] is (choice == "GPU")


@pytest.mark.parametrize("name", ["Apple M4 Pro", "Apple M4 Pro (GPU)", "Apple M4 Pro (GPU - 20 cores)"])
def test_matching_cache_uses_hardware_name_without_cycles_suffix(metal, name, tmp_path):
    metal.devices[0].name = name
    params = {"engine": "cycles", "use_gpu": True}
    assert _run(params, auto_device=True)["use_gpu"] is False
    folder = tmp_path / "cycles/kernels/Apple_M4_Pro/integrator_shade_surface/PSO_GENERIC"
    folder.mkdir(parents=True)
    (folder / "kernel.bin").touch()
    assert _run(params, auto_device=True)["use_gpu"] is True


def test_unknown_device_description_keeps_gpu(metal):
    metal.devices[0].name = "Apple M4 Pro (Other)"
    assert _run({"engine": "cycles", "use_gpu": True}, auto_device=True)["use_gpu"] is True
