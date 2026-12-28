# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Geometry captured once at the start of a Moodboard scale or rotation."""

from dataclasses import dataclass
import math

from ..constants import (
    IMAGE_SCALE_MAX, IMAGE_SCALE_MIN,
    TEXTBOX_FONT_SIZE_MAX, TEXTBOX_FONT_SIZE_MIN,
    TEXTBOX_HEIGHT_MAX, TEXTBOX_HEIGHT_MIN, TEXTBOX_WIDTH_MAX, TEXTBOX_WIDTH_MIN,
)
from .frame_geometry import bounds_of, rect_center
from .moodboard_utils import get_moodboard_image_display_size


@dataclass(frozen=True)
class _Item:
    index: int
    pointer: int
    x: float
    y: float
    width: float
    height: float
    angle: float
    scale: float = 0
    font: int = 0

    def bounds(self):
        """Rotate about the item's own centre, as the native draw pass does."""
        a = math.radians(self.angle)
        c, s = abs(math.cos(a)), abs(math.sin(a))
        rx = (c * self.width + s * self.height) / 2
        ry = (s * self.width + c * self.height) / 2
        x, y = self.x + self.width / 2, self.y + self.height / 2
        return x - rx, y - ry, x + rx, y + ry

    def limits(self):
        if self.font:
            return (max(TEXTBOX_WIDTH_MIN / self.width, TEXTBOX_HEIGHT_MIN / self.height,
                        TEXTBOX_FONT_SIZE_MIN / self.font),
                    min(TEXTBOX_WIDTH_MAX / self.width, TEXTBOX_HEIGHT_MAX / self.height,
                        TEXTBOX_FONT_SIZE_MAX / self.font))
        return IMAGE_SCALE_MIN / self.scale, IMAGE_SCALE_MAX / self.scale


class SelectionTransform:
    """A single pivot and a single ratio preserve the spacing within a selection."""

    def __init__(self, scene, images, textboxes):
        self.scene_uid = scene.session_uid
        self.items = []
        for index in images:
            image = scene.mixie_moodboard_images[index]
            w, h = get_moodboard_image_display_size(image.image, image.scale)
            self.items.append(_Item(index, image.as_pointer(), image.position_x, image.position_y,
                                    w, h, image.rotation, scale=image.scale))
        for index in textboxes:
            box = scene.mixie_moodboard_textboxes[index]
            self.items.append(_Item(index, box.as_pointer(), box.position_x, box.position_y,
                                    box.width, box.height, box.rotation, font=box.font_size))
        if self.items:
            self.pivot = rect_center(bounds_of([item.bounds() for item in self.items], padding=0))
            limits = [item.limits() for item in self.items]
            self.minimum = max(lo for lo, _ in limits)
            self.maximum = min(hi for _, hi in limits)

    def _live(self, scene):
        if scene.session_uid != self.scene_uid:
            return
        for start in self.items:
            rows = scene.mixie_moodboard_textboxes if start.font else scene.mixie_moodboard_images
            if start.index < len(rows):
                obj = rows[start.index]
                if obj.as_pointer() == start.pointer:
                    yield obj, start

    def scale(self, scene, factor):
        ratio = max(self.minimum, min(self.maximum, factor))
        px, py = self.pivot
        for obj, start in self._live(scene):
            obj.position_x = start.x + (start.x - px) * (ratio - 1)
            obj.position_y = start.y + (start.y - py) * (ratio - 1)
            if start.font:
                obj.width = start.width * ratio
                obj.height = start.height * ratio
                obj.font_size = round(start.font * ratio)
            else:
                obj.scale = start.scale * ratio

    def rotate(self, scene, degrees):
        a = math.radians(degrees)
        c, s = math.cos(a), math.sin(a)
        px, py = self.pivot
        for obj, start in self._live(scene):
            # Positions store lower-left corners. Only the centre orbits the pivot.
            dx, dy = start.x + start.width / 2 - px, start.y + start.height / 2 - py
            obj.position_x = start.x + dx * (c - 1) - dy * s
            obj.position_y = start.y + dy * (c - 1) + dx * s
            obj.rotation = (start.angle + degrees) % 360 if degrees else start.angle
