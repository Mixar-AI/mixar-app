# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The hub's viewport still is refused while a window is being resized.

macOS runs timers from inside its resize callback, and a viewport render there
ends the app (see ``scribble_mark/core/freeze.py:window_resizing``).
"""

from types import SimpleNamespace

import pytest

from mixar.modules.connector.core import scene_snapshot


@pytest.fixture
def viewport(monkeypatch):
    """A ``bpy`` whose viewport render is counted and gives one image."""
    renders = []

    def save_render(path):
        with open(path, "wb") as handle:
            handle.write(b"PNG")

    settings = SimpleNamespace(file_format="FFMPEG", media_type="VIDEO")
    window_manager = SimpleNamespace(mixar_window_resizing=False)
    scene = SimpleNamespace(render=SimpleNamespace(image_settings=settings))
    monkeypatch.setattr(scene_snapshot, "bpy", SimpleNamespace(
        context=SimpleNamespace(scene=scene, window_manager=window_manager),
        data=SimpleNamespace(images={"Render Result": SimpleNamespace(save_render=save_render)}),
        ops=SimpleNamespace(render=SimpleNamespace(opengl=lambda: renders.append(settings.file_format)))))
    return SimpleNamespace(renders=renders, settings=settings, window_manager=window_manager)


def test_no_render_runs_inside_a_window_resize(viewport):
    viewport.window_manager.mixar_window_resizing = True
    with pytest.raises(RuntimeError, match="resized"):
        scene_snapshot.capture_viewport_png()
    assert viewport.renders == []


def test_the_still_is_returned_once_the_resize_is_over(viewport):
    assert scene_snapshot.capture_viewport_png() == b"PNG"
    assert viewport.renders == ["PNG"]
    assert (viewport.settings.media_type, viewport.settings.file_format) == ("VIDEO", "FFMPEG")
