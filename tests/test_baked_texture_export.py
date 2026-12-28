# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.paint.core.bake import texture_export as export


@pytest.fixture
def scenes(monkeypatch):
    data = Mock()
    monkeypatch.setattr(export, "bpy", SimpleNamespace(data=data))
    return data.scenes


@pytest.mark.parametrize("fmt, floating, channels, depth, mode", [
    ("JPEG", True, 4, "8", "RGB"),
    ("PNG", True, 4, "16", "RGBA"),
    ("PNG", False, 3, "8", "RGB"),
    ("TIFF", True, 3, "16", "RGB"),
    ("OPEN_EXR", True, 4, "32", "RGBA"),
])
def test_outputs_use_a_neutral_private_scene(scenes, fmt, floating, channels, depth, mode):
    image = Mock(channels=channels, is_float=floating)
    assert export.save_baked_image(image, "texture", fmt)
    scene = scenes.new.return_value
    image.save_render.assert_called_once_with("texture", scene=scene)
    assert scene.display_settings.display_device == "sRGB"
    assert scene.view_settings.view_transform == "Standard"
    assert scene.view_settings.look == "None"
    assert scene.view_settings.exposure == 0 and scene.view_settings.gamma == 1
    s = scene.render.image_settings
    assert (s.file_format, s.color_depth, s.color_mode) == (fmt, depth, mode)
    scenes.remove.assert_called_once_with(scene)


def test_distinct_names_share_settings_and_a_failed_file_does_not_stop_the_batch(scenes):
    images = [Mock(is_float=False, channels=4) for _ in range(4)]
    images[1].save_render.side_effect = OSError("refused")
    pairs = zip(["Base:color", "Base/color", "BASE_COLOR", "Base_color-2"], images)
    assert export.save_baked_set(pairs, "out", ".png", "PNG") == 3
    paths = [Path(im.save_render.call_args.args[0]).name.casefold() for im in images]
    assert len(set(paths)) == 4
    scenes.new.assert_called_once()
    scenes.remove.assert_called_once_with(scenes.new.return_value)


def test_no_images_need_no_scene(scenes):
    assert export.save_baked_set([], "out", ".png", "PNG") == 0
    scenes.new.assert_not_called()


@pytest.mark.parametrize("saved", [False, True])
def test_folder_picker_opens_with_no_filename(saved):
    import ast
    import os
    path = Path(export.__file__).parents[2] / "ui/bake/operators/bake_export_operators.py"
    tree = ast.parse(path.read_text(encoding="utf8"))
    initial = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_initial_directory")
    ns = dict(bpy=SimpleNamespace(data=SimpleNamespace(filepath="project/scene.blend" if saved else "")), os=os)
    exec(compile(ast.Module(body=[initial], type_ignores=[]), "export", "exec"), ns)
    directory, filename = os.path.split(ns["_initial_directory"]())
    assert directory == ("project" if saved else os.path.expanduser("~"))
    assert not filename
