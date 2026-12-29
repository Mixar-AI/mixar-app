# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Finishing Cinema Mode hands the selection back.

Cinema Mode selects the directed camera so its gizmos and transform hotkeys
follow the shot (`select_camera_object`). `restore_view` brought the view,
the chrome and the gizmo flags back on Finish but not the selection, so the
object the user had been working on came back deselected and the transform
gizmo sat on the camera, usually out of view: "the gizmo disappeared".
"""

from contextlib import nullcontext
from types import SimpleNamespace

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "src/scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.director.core import viewport  # noqa: E402


class _Object:
    def __init__(self, name, selected=False):
        self.name = name
        self._selected = selected

    def select_get(self):
        return self._selected

    def select_set(self, state):
        self._selected = bool(state)


class _Objects(list):
    active = None

    @property
    def selected(self):
        return [obj for obj in self if obj.select_get()]

    def get(self, name):
        return next((obj for obj in self if obj.name == name), None)


class _Vector(tuple):
    def copy(self):
        return self


class _Region3D:
    view_perspective = 'CAMERA'
    view_location = _Vector((0.0, 0.0, 0.0))
    view_rotation = _Vector((1.0, 0.0, 0.0, 0.0))
    view_distance = 0.0
    view_camera_offset = (0.0, 0.0)
    view_camera_zoom = 0.0


def _session(monkeypatch, objects):
    space = SimpleNamespace(
        lock_camera=False, camera=None, region_3d=_Region3D(),
        show_gizmo=True, overlay=SimpleNamespace(show_text=True),
    )
    area = SimpleNamespace(tag_redraw=lambda: None)
    monkeypatch.setattr(
        viewport, "find_view3d_context", lambda _context: (None, area, None, space)
    )
    monkeypatch.setattr(viewport, "write_preview_range", lambda *_args: None)
    context = SimpleNamespace(
        view_layer=SimpleNamespace(objects=objects),
        temp_override=lambda **kw: nullcontext(),
    )
    return context, SimpleNamespace(name="Scene")


def _selected(objects):
    return [obj.name for obj in objects if obj.select_get()]


def test_finish_reselects_what_was_selected_before_the_session(monkeypatch):
    cube, camera = _Object("Cube", selected=True), _Object("Camera")
    objects = _Objects([cube, camera])
    objects.active = cube
    context, scene = _session(monkeypatch, objects)

    viewport.remember_view(context, scene)
    viewport.select_camera_object(context, camera)
    assert _selected(objects) == ["Camera"] and objects.active is camera

    viewport.restore_view(context, scene)

    assert _selected(objects) == ["Cube"]
    assert objects.active is cube


def test_finish_restores_an_empty_selection_too(monkeypatch):
    cube, camera = _Object("Cube"), _Object("Camera")
    objects = _Objects([cube, camera])
    context, scene = _session(monkeypatch, objects)

    viewport.remember_view(context, scene)
    viewport.select_camera_object(context, camera)
    viewport.restore_view(context, scene)

    assert _selected(objects) == []
    assert objects.active is None


def test_an_object_deleted_during_the_session_is_skipped(monkeypatch):
    cube = _Object("Cube", selected=True)
    lamp = _Object("Lamp", selected=True)
    camera = _Object("Camera")
    objects = _Objects([cube, lamp, camera])
    objects.active = lamp
    context, scene = _session(monkeypatch, objects)

    viewport.remember_view(context, scene)
    viewport.select_camera_object(context, camera)
    objects.remove(lamp)
    viewport.restore_view(context, scene)

    assert _selected(objects) == ["Cube"]
    assert objects.active is None


def test_restore_without_a_remembered_selection_leaves_it_alone(monkeypatch):
    """A state saved without a view layer (or by an older session) must not
    clear what is selected now."""
    cube, camera = _Object("Cube"), _Object("Camera", selected=True)
    objects = _Objects([cube, camera])
    objects.active = camera
    context, scene = _session(monkeypatch, objects)

    viewport.remember_view(SimpleNamespace(), scene)
    viewport.restore_view(context, scene)

    assert _selected(objects) == ["Camera"]
    assert objects.active is camera
