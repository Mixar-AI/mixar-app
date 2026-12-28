# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""Generation results stay in their own scene, at the requested point."""
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from mixar.modules.common.job_queue.core import placement, queue_download
from mixar.modules.common.job_queue.core.job import Job, JobState


@pytest.mark.parametrize("hook_fails", [False, True])
def test_finish_pins_the_hook_and_restores_the_visible_tab(monkeypatch, tmp_path, hook_fails):
    shown, origin = NS(name="Shown"), NS(name="Origin")
    shown_layer = NS(name="Shown layer")
    window = NS(scene=shown, view_layer=shown_layer, width=800, height=600, screen=NS(is_temporary=False))
    context = NS(window=window, window_manager=NS(windows=[window]))
    data = NS(scenes={"Shown": shown, "Origin": origin})
    monkeypatch.setattr(queue_download, "bpy", NS(context=context, data=data))
    monkeypatch.setattr(queue_download, "_render_running", lambda: False)
    monkeypatch.setattr(queue_download, "_record_output_landed", Mock())
    monkeypatch.setattr(queue_download, "_request_save_point", Mock())
    undo = Mock()
    monkeypatch.setitem(sys.modules, "mixar.modules.common.utils.undo", NS(push_undo_step=undo))
    seen = []

    def import_file(*args):
        seen.append(("import", window.scene.name))
        return "Part"

    def hook(names):
        seen.append((names, window.scene.name))
        if hook_fails:
            raise RuntimeError("could not place mesh")

    monkeypatch.setattr(queue_download, "import_file", import_file)
    job = Job(scene_name=origin.name, state=JobState.RUNNING_DOWNLOAD)
    job.on_imported = hook
    queue = NS(_jobs=[job], _notify=Mock(), _pump=Mock())
    queue_download.DownloadMixin._finish_import(queue, job, str(tmp_path / "test.glb"), "GLB")

    assert seen == [("import", origin.name), ("Part", origin.name)]
    assert window.scene is shown and window.view_layer is shown_layer
    if hook_fails:
        assert job.state == JobState.FAILED
        undo.assert_not_called()
    else:
        assert job.state == JobState.SUCCESS
        assert undo.call_args.kwargs["scene"] is origin


class Mesh(dict):
    parent = None


@pytest.mark.parametrize("parented", [False, True])
def test_placement_uses_the_normalized_transform_once(monkeypatch, parented):
    mesh = Mesh()
    mesh.matrix_basis = np.eye(4)
    mesh.matrix_world = np.eye(4)
    mesh.matrix_world[2, 3] = -1.5  # world matrix still has the pre-centering offset
    if parented:
        mesh.parent = NS(parent=None, matrix_world=np.eye(4))
        mesh.parent.matrix_world[0, 3] = 2.0
    layer = Mock()
    monkeypatch.setitem(sys.modules, "bpy", NS(data=NS(objects={"Model": mesh}),
                                              context=NS(view_layer=layer)))
    monkeypatch.setitem(sys.modules, "mathutils", NS(Matrix=np.array, Vector=np.array))

    assert placement.apply_placement("Model", {"location": [4, 3, 0.5]})
    layer.update.assert_called_once()
    if parented:
        assert list(mesh.parent.matrix_world[:3, 3]) == [6, 3, 0.5]
        assert mesh.matrix_world[2, 3] == -1.5
    else:
        assert list(mesh.matrix_world[:3, 3]) == [4, 3, 0.5]


@pytest.mark.parametrize("editing", [False, True])
def test_face_check_reads_live_edit_mesh_only_in_edit_mode(monkeypatch, editing):
    from mixar.modules.moodboard.ui.operators.agent_segment_ops import _has_faces

    faces = []
    mesh = NS(is_editmode=editing, polygons=[1] if editing else faces)
    edit = Mock(return_value=NS(faces=faces))
    monkeypatch.setitem(sys.modules, "bmesh", NS(from_edit_mesh=edit))
    assert not _has_faces(NS(data=mesh))
    faces.append(1)
    assert _has_faces(NS(data=mesh))
    assert edit.call_count == (2 if editing else 0)
