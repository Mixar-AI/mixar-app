# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sketch in Rendered shading with Cycles freezes the frame on screen.

``render.opengl`` leaves an external render engine out, so its still was the
grid over black (mixar-backend#2362). The live proof is
the harness case ``ap2362_sketch_cycles_rendered_e2e``; this pins the routing.
"""

from contextlib import nullcontext
from types import SimpleNamespace as NS

import pytest

from mixar.modules.scribble_mark.core import freeze
from mixar.modules.space_mixie_chat.core import image_utils


def _capture(monkeypatch, tmp_path, engine, shading, saved=True):
    calls = []

    def region_capture(filepath):
        # The overlay must stay out of the redraw that is read back.
        calls.append(("read", freeze.capturing_display, overrides[-1]))
        return saved

    def opengl(**kwargs):
        calls.append(("opengl", freeze.capturing_display, kwargs))

    render = NS(engine=engine, filepath="", resolution_x=1, resolution_y=1,
                resolution_percentage=100, image_settings=NS(file_format="PNG"))
    space = NS(shading=NS(type=shading), region_3d=NS(view_perspective="PERSP"))
    area = NS(spaces=NS(active=space))
    region = NS(width=4, height=3)
    window = NS(mixar_region_capture=region_capture)
    overrides = []

    def temp_override(**kwargs):
        overrides.append(kwargs)
        return nullcontext()

    context = NS(scene=NS(render=render), temp_override=temp_override)
    monkeypatch.setattr(image_utils, "get_mixar_screenshots_dir", lambda: str(tmp_path))
    monkeypatch.setattr(freeze.bpy.ops, "render", NS(opengl=opengl))
    monkeypatch.setattr(freeze.os.path, "exists", lambda path: True)
    monkeypatch.setattr(freeze, "_load_packed", lambda path, name: name)
    result = freeze.capture_region_still(context, window, area, region, "frame")
    assert not freeze.capturing_display
    return result, calls, {"window": window, "area": area, "region": region}


@pytest.mark.parametrize("engine", ["CYCLES", "HYDRA_STORM"])
def test_external_engine_rendered_freezes_the_region_on_screen(monkeypatch, tmp_path, engine):
    result, calls, target = _capture(monkeypatch, tmp_path, engine, "RENDERED")
    assert result == "frame"
    assert calls == [("read", True, target)]


def test_failed_read_refuses_to_arm(monkeypatch, tmp_path):
    result, _calls, _target = _capture(monkeypatch, tmp_path, "CYCLES", "RENDERED", saved=False)
    assert result is None


@pytest.mark.parametrize("engine,shading", [
    ("CYCLES", "SOLID"), ("CYCLES", "MATERIAL"), ("CYCLES", "WIREFRAME"),
    ("BLENDER_EEVEE", "RENDERED"), ("BLENDER_WORKBENCH", "RENDERED"),
])
def test_other_modes_keep_the_offscreen_render(monkeypatch, tmp_path, engine, shading):
    result, calls, _target = _capture(monkeypatch, tmp_path, engine, shading)
    assert result == "frame"
    assert [c[0] for c in calls] == ["opengl"]
