# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Duplicating a painted image copies its unsaved pixels exactly, and in bulk.

Going through a Python list held about 32 bytes per channel value: a 4K image
took over two gigabytes and froze the window for seconds.
"""

import sys
import tracemalloc
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import numpy
import pytest

# The paint package imports these; the root conftest does not stub them.
for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.utils import blender_commons_image as commons  # noqa: E402


class _Pixels:
    """Image.pixels: floats to Python, stored as 8-bit values unless the image is float."""

    def __init__(self, image):
        self._image = image

    def _read(self):
        stored = self._image.stored
        return stored if self._image.is_float else stored.astype(numpy.float32) / numpy.float32(255)

    def _write(self, values):
        if len(values) != len(self):
            raise TypeError(f"expected sequence size {len(self)}, got {len(values)}")
        if self._image.is_float:
            self._image.stored = values.copy()
        else:
            self._image.stored = numpy.rint(values.clip(0, 1) * 255).astype(numpy.uint8)

    def __len__(self):
        return self._image.stored.size

    def __iter__(self):
        return iter(self._read().tolist())

    def foreach_get(self, buffer):
        buffer[:] = self._read()

    def foreach_set(self, buffer):
        self._write(buffer)


class _Image:
    """The parts of bpy.types.Image that duplicating touches."""

    def __init__(self, stored, is_float, source="GENERATED", packed_file=None, filepath=""):
        self.stored, self.is_float, self.source = stored, is_float, source
        self.packed_file, self.filepath = packed_file, filepath
        self.name, self.is_dirty = "Paint", True

    @property
    def pixels(self):
        return _Pixels(self)

    @pixels.setter
    def pixels(self, values):
        _Pixels(self)._write(numpy.array(values, dtype=numpy.float32))

    def copy(self):
        # Blender's copy reads its pixels from the source again, without the
        # unsaved strokes.
        copied = _Image(numpy.zeros_like(self.stored), self.is_float, self.source,
                        self.packed_file, self.filepath)
        copied.is_dirty = False
        return copied

    def update(self):
        self.is_dirty = True


def _painted(is_float, channels, side=16):
    rng = numpy.random.default_rng(7)
    count = side * side * channels
    if not is_float:
        return rng.integers(0, 256, count, dtype=numpy.uint8)
    # Beyond 0-1 too: baked displacement and HDR colours are stored as they are.
    return rng.uniform(-4, 64, count).astype(numpy.float32)


@pytest.fixture(autouse=True)
def blender(monkeypatch):
    monkeypatch.setattr(commons, "bpy", NS(data=NS(images=[])))
    monkeypatch.setattr(commons, "get_unique_name", lambda name, _items: name + ".001")


@pytest.mark.parametrize("is_float", [False, True], ids=["byte", "float"])
@pytest.mark.parametrize("channels", [1, 3, 4])
@pytest.mark.parametrize("origin", [
    {"source": "GENERATED"},
    {"source": "FILE", "packed_file": object(), "filepath": "//paint.png"},
], ids=["generated", "packed"])
def test_copy_holds_the_unsaved_pixels(is_float, channels, origin):
    image = _Image(_painted(is_float, channels), is_float, **origin)
    as_a_list = image.copy()
    as_a_list.pixels = list(image.pixels)

    copied = commons.duplicate_image(image)

    assert copied is not image and copied.name == "Paint.001"
    assert copied.stored.dtype == image.stored.dtype
    numpy.testing.assert_array_equal(copied.stored, image.stored)
    numpy.testing.assert_array_equal(copied.stored, as_a_list.stored)


def test_clean_image_is_left_to_blender():
    image = _Image(_painted(False, 4), False)
    image.is_dirty = False
    assert not commons.duplicate_image(image).stored.any()


def test_copy_takes_memory_in_proportion_to_the_pixels():
    image = _Image(_painted(True, 4, side=256), True)
    tracemalloc.start()
    try:
        commons.duplicate_image(image)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 4 * image.stored.nbytes
