# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""An export never changes the project's paint pictures.

Setting a picture's colour space makes Blender drop its pixels, also when the
value stays the same; unsaved ones are lost. ``create_export_material`` did
that to the metallic, roughness, AO and normal pictures of the project.

``_Picture`` behaves like Blender's image in the three ways that matter here
(checked in the real app by ``tests/qa/export_pictures_blender_smoke.py``,
which the last test runs when a build is there): setting the colour space
loads the saved pixels again, ``copy()`` holds only the saved pixels, and a
picture without saved pixels comes back blank.
"""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace as NS

import numpy as np
import pytest

from mixar.modules.space_mixie_chat.core import export_materials, export_obj_textures

ROOT = Path(__file__).parents[1]
PAINT = "mixar.modules.paint"
SOCKETS = {"Color": "Base Color", "Metallic": "Metallic", "Roughness": "Roughness", "Normal": "Normal"}
CHANNELS = {"Color": "RGB", "Metallic": "VALUE", "Roughness": "VALUE", "AO": "VALUE", "Normal": "NORMAL"}
PAINTED = np.full(16, 0.6, dtype=np.float32)
SAVED = np.full(16, 0.3, dtype=np.float32)
BLANK = np.zeros(16, dtype=np.float32)


class _Pixels:
    def __init__(self, picture):
        self.picture = picture

    def __len__(self):
        return len(self.picture.held)

    def foreach_get(self, out):
        out[:] = self.picture.held

    def foreach_set(self, values):
        self.picture.held = np.array(values)
        self.picture.is_dirty = True


class _ColourSpace:
    def __init__(self, picture, name):
        self.picture, self._name = picture, name

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        self._name = value
        self.picture.load()

    @property
    def is_data(self):
        return self._name == "Non-Color"

    @is_data.setter
    def is_data(self, value):
        self.name = "Non-Color" if value else self._name


class _Picture:
    size = (2, 2)
    source = "FILE"
    users = 1  # the paint stack

    def __init__(self, images, name, saved, painted, space):
        self.images, self.name, self.saved = images, name, saved
        images.append(self)
        self.colorspace_settings = _ColourSpace(self, space)
        self.pixels = _Pixels(self)
        self.load()
        if painted:
            self.pixels.foreach_set(PAINTED)

    def load(self):
        self.held = BLANK if self.saved is None else self.saved
        self.is_dirty = False

    def copy(self):
        copy = _Picture(self.images, self.name + ".001", self.saved, False, self.colorspace_settings.name)
        copy.users = 0
        return copy

    def state(self):
        return self.name, self.colorspace_settings.name, self.is_dirty, self.held.tobytes()


class _Nodes(list):
    def new(self, kind):
        node = _Node(kind)
        self.append(node)
        return node


class _Node:
    def __init__(self, kind):
        self.type = "TEX_IMAGE" if kind == "ShaderNodeTexImage" else kind
        self.inputs = _Sockets()
        self.outputs = _Sockets()
        self._image = None

    location = property(lambda self: NS(x=self._at[0], y=self._at[1]),
                        lambda self, at: setattr(self, "_at", at))
    image = property(lambda self: self._image)

    @image.setter
    def image(self, value):
        self._image = value
        value.users += 1


class _Sockets(dict):
    def __missing__(self, key):
        return self.setdefault(key, NS(default_value=None))  # any socket, by name or index

    def get(self, key, default=None):
        return self[key]


class _Links(list):
    def new(self, output, socket):
        self.append(NS(from_socket=output, to_socket=socket))


def _load(monkeypatch, name, **attrs):
    """A paint module from its file (the package needs the whole of Blender),
    or a stand-in with ``attrs``."""
    dotted = f"{PAINT}.{name}"
    if attrs:
        module = ModuleType(dotted)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, dotted, module)
        return module
    path = ROOT / "src/scripts" / (dotted.replace(".", "/") + ".py")
    spec = importlib.util.spec_from_file_location(dotted, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, dotted, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def project(monkeypatch):
    """``make(saved, painted, space)`` -> an object with one baked paint stack."""
    images, materials = [], []
    _load(monkeypatch, "utils.bsdf_constants", CHANNEL_TO_BSDF_SOCKET=SOCKETS)
    _load(monkeypatch, "core.io.utils.bsdf_connections", get_bsdf_socket_name=SOCKETS.get,
          get_companion_socket_for_target=lambda name: None)
    revert_material = _load(monkeypatch, "core.asset_export.revert_material")
    bake_and_assign = _load(monkeypatch, "core.asset_export.bake_and_assign")

    def new_material(name):
        material = _Material(name)
        materials.append(material)
        return material

    def remove_material(material):
        materials.remove(material)
        for node in material.node_tree.nodes:
            if node.image is not None:
                node.image.users -= 1

    fake = NS(data=NS(
        materials=NS(new=new_material, remove=remove_material,
                     get=lambda name: next((m for m in materials if m.name == name), None)),
        images=NS(remove=images.remove)))
    monkeypatch.setattr(bake_and_assign, "bpy", fake)
    monkeypatch.setattr(revert_material, "bpy", fake)

    def make(saved, painted, space):
        pictures = {name: _Picture(images, name, saved, painted, "sRGB" if name == "Color" else space)
                    for name in CHANNELS}
        tree = NS(mp=NS(channels=[NS(name=n, type=t, baked=n) for n, t in CHANNELS.items()]),
                  nodes={n: NS(image=p) for n, p in pictures.items()})
        paint = new_material("Paint")
        paint.paint = NS(node_tree=tree)
        obj = _Object(paint)
        return NS(obj=obj, tree=tree, paint=paint, pictures=pictures, images=images, materials=materials,
                  create=bake_and_assign.create_export_material,
                  revert=revert_material.revert_to_original_material)
    monkeypatch.setattr(export_materials, "active_mixar_nodes",
                        lambda material: [material.paint] if material.paint else [])
    return make


class _Material(dict):
    def __init__(self, name):
        self.name, self.paint = name, None
        self.users = 0
        self.node_tree = NS(nodes=_Nodes(), links=_Links())

    __hash__ = object.__hash__
    __eq__ = object.__eq__
    __bool__ = lambda self: True


class _Slots(list):
    def __setitem__(self, index, material):
        self[index].users -= 1
        material.users += 1
        super().__setitem__(index, material)


class _Object:
    def __init__(self, *materials):
        self.name = "Cube"
        self.data = NS(materials=_Slots(materials))
        self.active_material_index = 0
        for material in materials:
            material.users += 1

    @property
    def active_material(self):
        return self.data.materials[self.active_material_index]


def _exported(material):
    """What the exporter reads, per channel."""
    return {node.label: node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE"}


STATES = {"generated": (None, True), "edited file or pack": (SAVED, True), "saved or packed": (SAVED, False)}


@pytest.mark.parametrize("space", ["Non-Color", "sRGB"])
@pytest.mark.parametrize("state", STATES)
def test_asset_export_leaves_every_picture_as_it_is(project, state, space):
    """Click Export (the file window is open now), then cancel or finish:
    both end in ``revert_to_original_material``."""
    p = project(*STATES[state], space)
    before = {name: picture.state() for name, picture in p.pictures.items()}
    material = p.create(p.obj, p.tree.mp, p.tree)
    assert {name: picture.state() for name, picture in p.pictures.items()} == before
    read = _exported(material)
    assert set(read) == set(CHANNELS)
    for name, picture in read.items():
        assert picture.held.tobytes() == p.pictures[name].held.tobytes(), name
        assert picture.colorspace_settings.name == ("sRGB" if name == "Color" else "Non-Color"), name
        # Only a real change of colour space needs a copy.
        assert (picture is p.pictures[name]) == (name == "Color" or space == "Non-Color"), name
    assert p.revert(p.obj)
    assert {name: picture.state() for name, picture in p.pictures.items()} == before
    assert p.images == list(p.pictures.values()) and p.materials == [p.paint]
    assert p.obj.active_material is p.paint


@pytest.mark.parametrize("space", ["Non-Color", "sRGB"])
def test_agent_and_web_export_share_and_free_the_copies(project, space):
    """Two objects with one paint stack: one copy per picture, freed on exit."""
    p = project(SAVED, True, space)
    other = _Object(p.paint)
    before = {name: picture.state() for name, picture in p.pictures.items()}
    with export_materials.temporary_export_materials([p.obj, other]):
        read = _exported(p.obj.active_material)
        assert read == _exported(other.active_material)
        assert len(p.images) == len(CHANNELS) + (4 if space == "sRGB" else 0)
        assert all(picture.held.tobytes() == PAINTED.tobytes() for picture in read.values())
    assert {name: picture.state() for name, picture in p.pictures.items()} == before
    assert p.images == list(p.pictures.values()) and p.materials == [p.paint]


def test_a_picture_that_outgrew_its_saved_copy_keeps_its_pixels(project):
    """Resized since it was saved, or its file is gone."""
    p = project(SAVED, True, "sRGB")
    picture = p.pictures["Normal"]
    picture.size, picture.is_float = (4, 1), False
    copy = _exported(p.create(p.obj, p.tree.mp, p.tree))["Normal"]
    assert (copy.source, copy.generated_width, copy.generated_height) == ("GENERATED", 4, 1)
    assert copy.held.tobytes() == PAINTED.tobytes()


def test_agent_obj_export_writes_the_unsaved_pixels(tmp_path, monkeypatch):
    """Neither the packed bytes nor ``Image.copy()`` hold them: the picture
    beside the OBJ was the saved version, or blank for one never saved."""
    def pixel_copy(image, name):
        copy = NS(name=name)
        copy.save = lambda: Path(copy.filepath_raw).write_bytes(b"painted")
        return copy
    freed = []
    monkeypatch.setattr(export_obj_textures, "_pixel_copy", pixel_copy)
    monkeypatch.setattr(export_obj_textures, "bpy", NS(data=NS(images=NS(remove=freed.append))))
    for name, packed in (("Baked", None), ("Packed", NS(data=b"saved"))):
        picture = NS(name=name, size=(2, 2), packed_file=packed, filepath="", is_dirty=True)
        target = export_obj_textures.stage_image(picture, str(tmp_path), name)
        assert (tmp_path / f"{name}.png").read_bytes() == b"painted" and target.endswith(f"{name}.png")
    assert [copy.name for copy in freed] == ["Baked", "Packed"]


def _app():
    path = Path(os.environ.get("MIXAR_APP") or ROOT / "build/Dev/bin/Mixar.app")
    if path.suffix == ".app":
        path = path / "Contents/MacOS/Mixar"
    return path if path.is_file() and os.access(path, os.X_OK) else None


@pytest.mark.skipif(_app() is None, reason="no Mixar bundle (set MIXAR_APP or build build/Dev)")
def test_in_the_real_app(tmp_path):
    script = ROOT / "tests/qa/export_pictures_blender_smoke.py"
    run = subprocess.run([str(_app()), "--background", "--factory-startup", "--python", str(script)],
                         env=dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path)),
                         capture_output=True, text=True, timeout=600)
    line = next((l for l in run.stdout.splitlines() if l.startswith("__RESULT__ ")), None)
    assert line, run.stdout[-2000:] + run.stderr[-2000:]
    result = json.loads(line.removeprefix("__RESULT__ "))
    assert result["ok"], {name: faults for name, faults in result.get("faults", result).items() if faults}
