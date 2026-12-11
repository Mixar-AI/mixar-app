# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Moodboard Export / Copy write pictures with their colours unchanged.

Saving through the user's scene applied its AgX view transform: a generated
image's white (250,250,245) was written as (195,195,193) and skin greyed.
"""

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from mixar.modules.common.utils import image_save

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "src/scripts/mixar/modules"


@pytest.mark.parametrize("path, fmt", [
    ("a.png", "PNG"), ("a.JPG", "JPEG"), ("a.jpeg", "JPEG"), ("a.tga", "TARGA"),
    ("a.bmp", "BMP"), ("a.tif", "TIFF"), ("a.tiff", "TIFF"), ("a", "PNG"),
])
def test_format_follows_the_extension(path, fmt):
    assert image_save.file_format_for_path(path) == fmt


@pytest.mark.parametrize("channels, fmt, mode", [
    (4, "PNG", "RGBA"), (3, "PNG", "RGB"), (4, "JPEG", "RGB"),
])
def test_saves_through_the_neutral_scene(monkeypatch, channels, fmt, mode):
    used = {}

    @contextmanager
    def neutral(file_format, quality):
        settings = SimpleNamespace(file_format=file_format,
                                   color_mode="RGB" if file_format == "JPEG" else "RGBA")
        used.update(format=file_format, quality=quality)
        yield SimpleNamespace(render=SimpleNamespace(image_settings=settings))

    monkeypatch.setattr(image_save, "upload_export_scene", neutral)
    saved = []
    image = SimpleNamespace(channels=channels, save_render=lambda path, scene: saved.append(
        (path, scene.render.image_settings.color_mode)))
    image_save.save_image_unchanged(image, f"out.{fmt.lower()}", fmt)
    assert used == {"format": fmt, "quality": image_save.EXPORT_JPEG_QUALITY}
    assert saved == [(f"out.{fmt.lower()}", mode)]


def test_neutral_scene_is_standard_view():
    text = (MODULES / "common/utils/image_utils.py").read_text(encoding="utf-8")
    body = text[text.index("def upload_export_scene"):text.index("def _has_transparency")]
    for needle in ("view_transform = 'Standard'", "look = 'None'", "exposure = 0.0",
                   "gamma = 1.0", "display_device = 'sRGB'"):
        assert needle in body


def test_export_button_never_saves_through_the_user_scene():
    text = (MODULES / "moodboard/ui/operators/export_ops.py").read_text(encoding="utf-8")
    body = text[text.index("def _export_media_item"):text.index("class MIXIE_OT_moodboard_export_images")]
    assert "save_image_unchanged(item.image, filepath)" in body
    assert "save_render(" not in body
