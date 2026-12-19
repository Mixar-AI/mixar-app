# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The camera-view capture's temporary camera swap (freeze._camera_view_matches_region).

Fakes model the RNA behaviour that matters: ``hide_set(True)`` raises for an
object with no Base in the view layer, and writing ``space.camera`` also
writes ``scene.camera`` while the view follows the scene camera
(``use_local_camera`` off, ``rna_SpaceView3D_camera_update``).
"""

from types import SimpleNamespace

import pytest

from mixar.modules.scribble_mark.core import freeze, view_bake


class FakeObject:
    def __init__(self, name, type_, layer, in_layer=True, clip=(0.1, 100.0)):
        self.name = name
        self.type = type_
        self.data = SimpleNamespace(clip_start=clip[0], clip_end=clip[1]) if type_ == "CAMERA" else None
        self._layer = layer
        self.hidden = False
        if in_layer:
            layer.members[name] = self
        self.fail_unhide = False

    def hide_get(self, view_layer=None):
        return self.hidden

    def hide_set(self, state, view_layer=None):
        if view_layer.objects.get(self.name) is not self:
            if state:
                raise RuntimeError(f"Object '{self.name}' cannot be hidden because it is not in View Layer")
            return
        if not state and self.fail_unhide:
            raise RuntimeError("unhide failed")
        self.hidden = state


class FakeLayer:
    def __init__(self):
        self.members = {}
        self.objects = SimpleNamespace(get=self.members.get)


class FakeScene:
    def __init__(self, camera=None):
        self.camera = camera
        self.linked = []
        self.collection = SimpleNamespace(objects=SimpleNamespace(link=self.linked.append))


class FakeSpace:
    """``space.camera`` writes sync ``scene.camera`` unless the view is unlocked."""

    def __init__(self, scene, camera, locked=True):
        self._scene = scene
        self._camera = camera
        self.locked = locked
        self.clip_start, self.clip_end = 0.01, 1000.0
        self.region_3d = SimpleNamespace(
            view_perspective="CAMERA",
            view_matrix=SimpleNamespace(inverted_safe=lambda: "matrix"))
        self.writes = []

    @property
    def camera(self):
        return self._camera

    @camera.setter
    def camera(self, value):
        self.writes.append(value)
        self._camera = value
        if self.locked:
            self._scene.camera = value


@pytest.fixture
def rig(monkeypatch):
    layer = FakeLayer()
    removed = {"objects": [], "cameras": []}
    made = []
    clips = []

    def new_object(name, data):
        obj = SimpleNamespace(name=name, data=data, type="CAMERA", matrix_world=None)
        made.append(obj)
        return obj

    fake_bpy = SimpleNamespace(
        context=SimpleNamespace(view_layer=layer),
        data=SimpleNamespace(
            objects=SimpleNamespace(new=new_object,
                                    remove=lambda o, do_unlink=False: removed["objects"].append(o)),
            cameras=SimpleNamespace(remove=lambda d: removed["cameras"].append(d)),
        ),
    )
    monkeypatch.setattr(freeze, "bpy", fake_bpy)

    def fake_camera_data(name, rv3d, region, space, clip=None):
        clips.append(clip)
        return SimpleNamespace(name=name + "_data")
    monkeypatch.setattr(view_bake, "camera_data_for_region", fake_camera_data)
    return SimpleNamespace(layer=layer, removed=removed, made=made, clips=clips)


def _area(space):
    return SimpleNamespace(spaces=SimpleNamespace(active=space))


def _capture(scene, space, body=None):
    seen = {}
    with freeze._camera_view_matches_region(scene, _area(space), SimpleNamespace(width=800, height=600)):
        seen["view_camera"] = space.camera
        seen["scene_camera"] = scene.camera
        if body:
            body()
    return seen


def _assert_cleaned(rig, scene, space, camera, scene_camera):
    assert space.camera is camera
    assert scene.camera is scene_camera
    assert rig.removed["objects"] == rig.made and len(rig.made) == 1
    assert len(rig.removed["cameras"]) == 1


def test_camera_in_an_excluded_collection_still_swaps(rig):
    """(2a) No Base in the view layer: hide_set(True) raises; the capture must not."""
    scene = FakeScene()
    cam = FakeObject("Camera", "CAMERA", rig.layer, in_layer=False)
    scene.camera = cam
    space = FakeSpace(scene, cam)
    seen = _capture(scene, space)
    assert seen["view_camera"] is rig.made[0]
    assert cam.hidden is False
    _assert_cleaned(rig, scene, space, cam, cam)


def test_visible_camera_is_hidden_for_the_capture_and_shown_after(rig):
    scene = FakeScene()
    cam = FakeObject("Camera", "CAMERA", rig.layer)
    scene.camera = cam
    space = FakeSpace(scene, cam)
    hidden_during = []
    _capture(scene, space, body=lambda: hidden_during.append(cam.hidden))
    assert hidden_during == [True]
    assert cam.hidden is False
    assert rig.clips == [(0.1, 100.0)]
    _assert_cleaned(rig, scene, space, cam, cam)


def test_a_failing_render_restores_everything(rig):
    """(2b) The capture body raising still restores the view and drops the stand-in."""
    scene = FakeScene()
    cam = FakeObject("Camera", "CAMERA", rig.layer)
    scene.camera = cam
    space = FakeSpace(scene, cam)

    def boom():
        raise RuntimeError("render.opengl failed")
    with pytest.raises(RuntimeError):
        _capture(scene, space, body=boom)
    assert cam.hidden is False
    _assert_cleaned(rig, scene, space, cam, cam)


def test_a_failing_unhide_does_not_skip_the_camera_restore(rig):
    """(2b) space.camera is restored before anything that can raise."""
    scene = FakeScene()
    cam = FakeObject("Camera", "CAMERA", rig.layer)
    cam.fail_unhide = True
    scene.camera = cam
    space = FakeSpace(scene, cam)
    _capture(scene, space)
    _assert_cleaned(rig, scene, space, cam, cam)


def test_view_without_its_own_camera_never_clears_the_scene_camera(rig):
    """(2b) previous space.camera None: restoring it must not leave scene.camera None."""
    scene = FakeScene()
    cam = FakeObject("Camera", "CAMERA", rig.layer)
    scene.camera = cam
    space = FakeSpace(scene, None)
    seen = _capture(scene, space)
    assert seen["view_camera"] is rig.made[0]
    assert space.camera is None
    assert scene.camera is cam
    assert rig.removed["objects"] == rig.made


def test_unlocked_view_leaves_the_scene_camera_alone(rig):
    scene = FakeScene()
    scene_cam = FakeObject("SceneCam", "CAMERA", rig.layer)
    view_cam = FakeObject("ViewCam", "CAMERA", rig.layer)
    scene.camera = scene_cam
    space = FakeSpace(scene, view_cam, locked=False)
    seen = _capture(scene, space)
    assert seen["scene_camera"] is scene_cam
    _assert_cleaned(rig, scene, space, view_cam, scene_cam)


def test_looking_through_a_light_swaps_in_the_stand_in(rig):
    """(2c) Ctrl+Numpad0 on a light: still letterboxed, so swap; never hide the light."""
    scene = FakeScene()
    cam = FakeObject("Camera", "CAMERA", rig.layer)
    light = FakeObject("Light", "LIGHT", rig.layer)
    scene.camera = cam
    space = FakeSpace(scene, light, locked=False)
    hidden_during = []
    seen = _capture(scene, space, body=lambda: hidden_during.append(light.hidden))
    assert seen["view_camera"] is rig.made[0]
    assert hidden_during == [False]
    assert rig.clips == [(space.clip_start, space.clip_end)]
    _assert_cleaned(rig, scene, space, light, cam)


def test_outside_camera_view_nothing_changes(rig):
    scene = FakeScene()
    cam = FakeObject("Camera", "CAMERA", rig.layer)
    scene.camera = cam
    space = FakeSpace(scene, cam)
    space.region_3d.view_perspective = "PERSP"
    _capture(scene, space)
    assert space.writes == [] and rig.made == []
