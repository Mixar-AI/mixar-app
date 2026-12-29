# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Copying or filling pixels must work on 8-bit images, not only on float ones.

The C++ baking operators need a float buffer. Without one they cancel and report
nothing, so an 8-bit copy sent to them left the target image as it was.
"""

import sys
from itertools import product
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import numpy as np
import pytest

for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.core.element import pixel_operations  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OPERATORS = ROOT / "src/source/blender/editors/space_baking/baking_ops_pixels.cc"
SIZE = (4, 3)
IS_FLOAT = {"8-bit": False, "float": True}


class _Image:
    """An image whose 8-bit variant rounds what is written, as Blender's does."""

    def __init__(self, name, is_float, value):
        self.name, self.is_float, self.size = name, is_float, SIZE
        self.values = np.full(SIZE[0] * SIZE[1] * 4, value, dtype=np.float32)
        self.pixels = NS(foreach_get=self._read, foreach_set=self._write)

    def _read(self, buffer):
        buffer[:] = self.values

    def _write(self, buffer):
        self.values = np.array(buffer, dtype=np.float32)
        if not self.is_float:
            self.values = np.round(self.values * 255) / 255

    def update(self):
        pass

    @property
    def grid(self):
        return self.values.reshape(SIZE[1], SIZE[0], 4)


class _Operators:
    """The C++ operators: they edit float images and cancel for any other."""

    def __init__(self, *images):
        self.images, self.used = {image.name: image for image in images}, []

    def _run(self, name, images, edit):
        images = [self.images[image] for image in images]
        if not all(image.is_float for image in images):
            return {"CANCELLED"}
        self.used.append(name)
        edit(*(image.grid for image in images))
        return {"FINISHED"}

    @staticmethod
    def _areas(p):
        rows, columns = p["copy_height"], p["copy_width"]
        return (np.s_[p["src_start_y"]:p["src_start_y"] + rows, p["src_start_x"]:p["src_start_x"] + columns],
                np.s_[p["start_y"]:p["start_y"] + rows, p["start_x"]:p["start_x"] + columns])

    def copy_image_pixels(self, src_image, dest_image, **p):
        source, target = self._areas(p)

        def edit(src, dest):
            dest[target] = src[source]
        return self._run("copy", (src_image, dest_image), edit)

    def copy_image_channel_pixels(self, src_image, dest_image, src_idx, dest_idx, invert_value, **p):
        source, target = self._areas(p)

        def edit(src, dest):
            values = src[source][..., src_idx]
            dest[target][..., dest_idx] = 1.0 - values if invert_value else values
        return self._run("channel", (src_image, dest_image), edit)

    def set_image_pixels(self, image, color, start_x, start_y, fill_width, fill_height, **_):
        def edit(dest):
            dest[start_y:start_y + fill_height, start_x:start_x + fill_width] = color
        return self._run("fill", (image,), edit)


@pytest.fixture
def operators(monkeypatch):
    def install(*images):
        ops = _Operators(*images)
        monkeypatch.setattr(pixel_operations, "bpy", NS(ops=NS(baking=ops)))
        monkeypatch.setattr(pixel_operations, "_HAS_CPP_BACKEND", True)
        return ops
    return install


@pytest.mark.parametrize("source,target", product(IS_FLOAT, repeat=2))
def test_copy_reaches_the_target(operators, source, target):
    src, dest = _Image("src", IS_FLOAT[source], 0.6), _Image("dest", IS_FLOAT[target], 0.0)
    ops = operators(src, dest)
    pixel_operations.copy_image_pixels(src, dest)
    assert np.allclose(dest.values, 0.6)
    assert ops.used == (["copy"] if source == target == "float" else [])


@pytest.mark.parametrize("source,target", product(IS_FLOAT, repeat=2))
def test_copy_into_an_atlas_segment_touches_only_that_segment(operators, source, target):
    src, dest = _Image("src", IS_FLOAT[source], 0.6), _Image("dest", IS_FLOAT[target], 0.0)
    operators(src, dest)
    part = NS(width=2, height=1, tile_x=1, tile_y=2)
    pixel_operations.copy_image_pixels(src, dest, part, NS(width=2, height=1, tile_x=0, tile_y=0))
    expected = np.zeros((SIZE[1], SIZE[0], 4))
    expected[2:3, 2:4] = 0.6
    assert np.allclose(dest.grid, expected)


@pytest.mark.parametrize("invert,expected", [(False, 0.6), (True, 0.4)])
@pytest.mark.parametrize("source,target", product(IS_FLOAT, repeat=2))
def test_copy_of_one_channel_leaves_the_others(operators, source, target, invert, expected):
    src, dest = _Image("src", IS_FLOAT[source], 0.6), _Image("dest", IS_FLOAT[target], 1.0)
    ops = operators(src, dest)
    pixel_operations.copy_image_channel_pixels(src, dest, 0, 3, invert_value=invert)
    assert np.allclose(dest.grid[..., 3], expected)
    assert np.allclose(dest.grid[..., :3], 1.0)
    assert ops.used == (["channel"] if source == target == "float" else [])


@pytest.mark.parametrize("target", IS_FLOAT)
def test_fill_reaches_the_image(operators, target):
    image = _Image("image", IS_FLOAT[target], 0.0)
    ops = operators(image)
    pixel_operations.set_image_pixels(image, (1.0, 0.6, 0.2, 1.0))
    assert np.allclose(image.grid, (1.0, 0.6, 0.2, 1.0))
    assert ops.used == (["fill"] if target == "float" else [])


def test_the_operators_still_need_a_float_buffer():
    """If the C++ side learns 8-bit images, `_cpp_can_edit` can go."""
    source = OPERATORS.read_text(encoding="utf-8")
    assert source.count("_ibuf->float_buffer.data)") == 4  # source and target of both copies
    assert source.count("!ibuf->float_buffer.data)") == 1  # the fill
