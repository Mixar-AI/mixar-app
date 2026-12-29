# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""The worker's ``reference`` job (``common/render_worker/reference_job.py``)
with ``bpy`` stubbed: the reference itself is opened with its scripts off,
each op reaches its implementation, a query runs through the agent's own
``ScriptExecutor`` on a copy saved in the worker's temp folder, and failures
are fixed codes. The real file, render and sandbox are proven in the built
app (see docs/modules/render-worker.md)."""

import json
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.common.render_worker import reference_job, worker_jobs


@pytest.fixture
def fake(monkeypatch, tmp_path):
    bpy = MagicMock(name="bpy")
    calls = []

    def open_file(**kw):
        calls.append(("open", kw))
        return {"FINISHED"}

    bpy.ops.wm.open_mainfile.side_effect = open_file
    bpy.ops.wm.save_as_mainfile.side_effect = lambda **kw: calls.append(("save_as", kw))
    monkeypatch.setattr(reference_job, "bpy", bpy)
    monkeypatch.setattr(worker_jobs, "bpy", bpy)
    path = tmp_path / "refs" / "kitchen.mixar"
    path.parent.mkdir()
    path.write_bytes(b"BLENDER")
    bpy.data.filepath = str(path)
    for kind in ("images", "libraries", "movieclips", "sounds", "cache_files", "volumes", "fonts"):
        setattr(bpy.data, kind, [])
    bpy.path.abspath = lambda value, library=None: value
    return SimpleNamespace(bpy=bpy, calls=calls, path=str(path), tmp=tmp_path)


def _job(fake, op, **params):
    return {"kind": "reference", "snapshot": fake.path, "params": dict(params, op=op),
            "out": str(fake.tmp / "out.json")}


def test_the_reference_is_opened_itself_with_its_scripts_off_and_never_saved(fake, monkeypatch):
    from mixar.modules.common.render_worker import reference_inspect
    monkeypatch.setattr(reference_inspect, "summarize", lambda name, size: {"success": True, "file": name,
                                                                          "size_bytes": size})
    outcome = worker_jobs.run(_job(fake, "inspect"))
    assert outcome["ok"] and outcome["seconds"]["load"] >= 0
    assert fake.calls == [("open", {"filepath": fake.path, "load_ui": False, "use_scripts": False})]
    assert json.load(open(outcome["out"])) == {"success": True, "file": "kitchen.mixar", "size_bytes": 7}


def test_an_unreadable_reference_is_a_fixed_code(fake):
    fake.bpy.ops.wm.open_mainfile.side_effect = RuntimeError(f"cannot read {fake.path}")
    outcome = worker_jobs.run(_job(fake, "inspect"))
    result = json.load(open(outcome["out"]))
    assert result["error"]["code"] == "reference_unreadable" and fake.path not in json.dumps(result)


def test_cancelled_open_never_renders_the_previous_document(fake, monkeypatch):
    fake.bpy.ops.wm.open_mainfile.side_effect = None
    fake.bpy.ops.wm.open_mainfile.return_value = {"CANCELLED"}
    view = MagicMock()
    monkeypatch.setattr(reference_job, "_view", view)
    outcome = worker_jobs.run(_job(fake, "view"))
    result = json.load(open(outcome["out"]))
    assert result["error"]["code"] == "reference_unreadable"
    assert "not enough memory" in result["error"]["message"]  # A failed allocation cancels the open.
    view.assert_not_called()


def test_the_crash_hook_fires_after_the_reference_is_open(fake, monkeypatch):
    crashed = []
    monkeypatch.setattr(worker_jobs, "_crash_now", lambda mode: crashed.append(mode))
    worker_jobs.run(dict(_job(fake, "inspect"), crash="segv", params={"op": "nope"}))
    worker_jobs.run(dict(_job(fake, "inspect"), crash="oom", params={"op": "nope"}))
    assert crashed == ["segv", "oom"]


def test_an_unknown_op_is_refused(fake):
    result = json.load(open(worker_jobs.run(_job(fake, "delete"))["out"]))
    assert result["error"]["code"] == "unknown_op"


def test_a_query_runs_in_the_agent_sandbox_on_a_copy_in_the_temp_folder(fake, monkeypatch):
    from mixar.modules.space_mixie_chat.core import executor

    seen = {}

    class Executor:
        def execute(self, script, **kwargs):
            seen.update(kwargs, script=script, saved=[c for c in fake.calls if c[0] == "save_as"])
            return SimpleNamespace(success=True, output="12 objects\n", error=None, return_value={"n": 12})

    monkeypatch.setattr(executor, "ScriptExecutor", Executor)
    result = json.load(open(worker_jobs.run(_job(fake, "query", script="print(len(bpy.data.objects))"))["out"]))
    assert result == {"success": True, "output": "12 objects\n", "output_truncated": False, "result": {"n": 12}}
    assert seen["script"] == "print(len(bpy.data.objects))"
    assert seen["push_undo"] is False and seen["tool_name"] == "query_folder_scene"
    assert seen["time_limit_s"] == reference_job.QUERY_TIME_LIMIT_S
    (_, save), = seen["saved"]
    copy = save["filepath"]
    assert save["copy"] is False and copy.startswith(tempfile.gettempdir()), "the worker's own temp folder"
    assert not copy.startswith(os.path.dirname(fake.path)), "never beside the reference"
    assert not os.path.exists(os.path.dirname(copy)), "the copy is removed after the query"


def test_a_failed_query_reports_the_scripts_error(fake, monkeypatch):
    from mixar.modules.space_mixie_chat.core import executor

    class Executor:
        def execute(self, script, **kwargs):
            return SimpleNamespace(success=False, output="", error="'bpy.ops.wm.open_mainfile' is not available",
                                   return_value=None)

    monkeypatch.setattr(executor, "ScriptExecutor", Executor)
    result = json.load(open(worker_jobs.run(_job(fake, "query", script="x"))["out"]))
    assert result["success"] is False and result["error"]["code"] == "query_failed"
    assert "open_mainfile" in result["error"]["message"]


def _scene(name, camera=None, objects=()):
    return SimpleNamespace(name=name, camera=camera, objects={o.name: o for o in objects},
                           view_layers=[SimpleNamespace(name="ViewLayer")])


def test_view_renders_a_named_camera_with_the_preview_job(fake, monkeypatch):
    camera = SimpleNamespace(name="Cam", type="CAMERA")
    scene = _scene("Scene", objects=[camera])
    fake.bpy.context.scene = scene
    fake.bpy.data.scenes = [scene]
    fake.bpy.data.objects = {"Cam": camera}
    renders = []
    monkeypatch.setattr(worker_jobs, "render_preview", lambda ctx, sc, vl, **kw: renders.append((sc, kw)) or {
        "status": "done", "image_url": "data:image/png;base64,UE5H", "render": {"width": 768, "height": 432,
                                                                            "engine": "BLENDER_EEVEE"}})
    result = json.load(open(worker_jobs.run(_job(fake, "view", camera="Cam", target=""))["out"]))
    assert result == {"success": True, "image_base64": "UE5H", "mime": "image/png", "width": 768, "height": 432,
                      "engine": "BLENDER_EEVEE", "scene": "Scene", "camera": "Cam", "target": None}
    assert scene.camera is camera and renders[0][1]["inspection"] is None


def test_view_frames_a_named_collection_with_the_inspection_rig(fake, monkeypatch):
    chair = SimpleNamespace(name="Chair", type="MESH")
    scene = _scene("Scene", objects=[chair])
    fake.bpy.context.scene = scene
    fake.bpy.data.scenes = [scene]
    fake.bpy.data.objects = {}
    fake.bpy.data.collections = {"Kitchen": SimpleNamespace(all_objects=[chair])}
    renders = []
    monkeypatch.setattr(worker_jobs, "render_preview", lambda ctx, sc, vl, **kw: renders.append(kw) or {
        "status": "done", "image_base64": "UE5H", "render": {"width": 768, "height": 576, "engine": "CYCLES"}})
    result = json.load(open(worker_jobs.run(_job(fake, "view", camera="", target="Kitchen"))["out"]))
    assert result["success"] and result["target"] == "Kitchen" and result["camera"] is None
    rig = renders[0]["inspection"]
    assert rig["focus_objects"] == ["Chair"] and rig["view"] == "hero" and rig["include_touching"] is False


@pytest.mark.parametrize("params, code", [({"camera": "Nope", "target": ""}, "camera_not_found"),
                                          ({"camera": "", "target": "Nope"}, "target_not_found")])
def test_view_names_what_it_could_not_find(fake, params, code):
    fake.bpy.context.scene = _scene("Scene", camera=object())
    fake.bpy.data.objects = {}
    fake.bpy.data.collections = {}
    result = json.load(open(worker_jobs.run(_job(fake, "view", **params))["out"]))
    assert result["error"]["code"] == code


def test_a_failed_render_is_a_fixed_code(fake, monkeypatch):
    fake.bpy.context.scene = _scene("Scene", camera=SimpleNamespace(name="Cam"))
    monkeypatch.setattr(worker_jobs, "render_preview", lambda *a, **kw: {"status": "failed",
                                                                        "error": "async_render_unavailable"})
    result = json.load(open(worker_jobs.run(_job(fake, "view", camera="", target=""))["out"]))
    assert result["error"] == {"code": "render_failed",
                               "message": "That scene could not be rendered (async_render_unavailable)"}


def test_a_query_reply_carries_no_absolute_path(fake, monkeypatch):
    """The script prints and returns ``bpy.data.filepath`` (the worker's copy),
    the reference's own path, a texture's path and a traceback line: none of
    them leaves as an absolute path."""
    from mixar.modules.space_mixie_chat.core import executor

    texture = "/Volumes/Studio Share/maps/wood albedo.png"
    fake.bpy.data.images = [SimpleNamespace(filepath="//../maps/wood albedo.png", library=None)]
    fake.bpy.path.abspath = lambda path, library=None: texture if path.startswith("//") else path

    def save_as(**kwargs):
        fake.calls.append(("save_as", kwargs))
        fake.bpy.data.filepath = kwargs["filepath"]

    fake.bpy.ops.wm.save_as_mainfile.side_effect = save_as
    home = os.path.expanduser("~")

    class Executor:
        def execute(self, script, **kwargs):
            copy = fake.bpy.data.filepath
            lines = [copy, fake.path, texture, "//../maps/wood albedo.png",
                     f'  File "{home}/Library/Mixar/scripts/thing.py", line 3, in <module>',
                     r"C:\Users\alice\Refs\kitchen.mixar"]
            return SimpleNamespace(success=True, output="\n".join(lines) + "\n", error=None,
                                   return_value={"filepath": copy, "paths": lines})

    monkeypatch.setattr(executor, "ScriptExecutor", Executor)
    result = json.load(open(worker_jobs.run(_job(fake, "query", script="print(bpy.data.filepath)"))["out"]))
    text = json.dumps(result)
    for leak in (os.path.dirname(fake.path), tempfile.gettempdir(), home, "/Volumes", "Studio Share",
                 "C:\\\\Users", "alice", "/Library/Mixar"):
        assert leak not in text, leak
    assert result["result"]["filepath"] == "reference.blend"
    assert not any(line.startswith(("/", "\\")) for line in result["output"].splitlines())
    assert result["output"].splitlines()[:4] == ["reference.blend", "kitchen.mixar", "wood albedo.png",
                                                 "wood albedo.png"]
    assert result["output_truncated"] is False


def test_a_long_query_output_is_capped_and_flagged(fake, monkeypatch):
    from mixar.modules.space_mixie_chat.core import executor

    class Executor:
        def execute(self, script, **kwargs):
            return SimpleNamespace(success=True, output="x" * (reference_job.MAX_QUERY_OUTPUT_CHARS + 5),
                                   error=None, return_value=None)

    monkeypatch.setattr(executor, "ScriptExecutor", Executor)
    result = json.load(open(worker_jobs.run(_job(fake, "query", script="x"))["out"]))
    assert len(result["output"]) == reference_job.MAX_QUERY_OUTPUT_CHARS and result["output_truncated"] is True
