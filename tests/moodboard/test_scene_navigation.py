# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest


@pytest.mark.parametrize("perspective", ["PERSP", "ORTHO", "CAMERA"])
def test_scene_import_keeps_view_during_setup_and_reframing(monkeypatch, perspective):
    from mixar.modules.moodboard.core import scene_importer as importer

    app = MagicMock()
    view = NS(view_perspective=perspective)
    space = NS(region_3d=view, lock_camera=True)
    app.context.screen.areas = [NS(type="VIEW_3D", spaces=[space])]
    app.context.scene.render = NS(resolution_x=800, resolution_y=600)
    camera = app.data.objects.new.return_value
    camera.data = NS(sensor_width=36, lens=50)
    monkeypatch.setattr(importer, "bpy", app)
    monkeypatch.setattr(importer, "_scene_state", {})
    monkeypatch.setattr(importer, "get_scene_bounding_sphere", lambda: (NS(x=0, y=1, z=2), 3))

    importer.init_scene()
    assert view.view_perspective == perspective
    importer._scene_state["objects"].append(object())
    importer.adjust_camera()
    assert camera.location[1:] == (1, 2)
    assert view.view_perspective == perspective
    assert space.lock_camera
