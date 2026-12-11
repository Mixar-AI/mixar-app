# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for moodboard system clipboard export helpers."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = (
    ROOT
    / "src/scripts/mixar/modules/moodboard/core/system_clipboard.py"
)


def _load_module():
    spec = spec_from_file_location("moodboard_system_clipboard", MODULE_PATH)
    module = module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_macos_path_is_an_argv_value_not_applescript_source(monkeypatch):
    module = _load_module()
    calls = []
    dangerous_path = '/tmp/image" & display dialog "oops.png'

    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda argv, **kwargs: calls.append((argv, kwargs)),
    )

    module._copy_png_to_clipboard_macos(dangerous_path)

    argv, kwargs = calls[0]
    assert argv == [
        'osascript',
        '-e',
        module._MACOS_CLIPBOARD_SCRIPT,
        dangerous_path,
    ]
    assert dangerous_path not in module._MACOS_CLIPBOARD_SCRIPT
    assert kwargs == {"check": True, "capture_output": True}


def test_blender_png_export_never_uses_the_user_scene(monkeypatch):
    """The user's scene renders with AgX, which washed copied images out."""
    module = _load_module()
    from mixar.modules.common.utils import image_save

    calls = []
    monkeypatch.setattr(image_save, "save_image_unchanged",
                        lambda image, path, fmt=None: calls.append((image, path, fmt)))
    settings = SimpleNamespace(file_format='JPEG', color_mode='BW')
    scene = SimpleNamespace(render=SimpleNamespace(image_settings=settings))
    image = SimpleNamespace(channels=4, save_render=lambda *a, **k: pytest.fail("user scene"))

    module.save_blender_image_to_png(image, "/tmp/output.png", scene)

    assert calls == [(image, "/tmp/output.png", "PNG")]
    assert (settings.file_format, settings.color_mode) == ('JPEG', 'BW')


def test_temporary_png_is_removed_after_clipboard_copy(monkeypatch, tmp_path):
    module = _load_module()
    temp_path = tmp_path / "clipboard.png"
    copied = []
    scene = object()
    image = object()

    class _TemporaryFile:
        name = str(temp_path)

        def __enter__(self):
            temp_path.write_bytes(b"")
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(
        module.tempfile,
        "NamedTemporaryFile",
        lambda **_kwargs: _TemporaryFile(),
    )
    monkeypatch.setattr(
        module,
        "save_blender_image_to_png",
        lambda actual_image, path, actual_scene: temp_path.write_bytes(b"png"),
    )
    monkeypatch.setattr(
        module,
        "copy_png_to_system_clipboard",
        lambda path: copied.append((path, Path(path).read_bytes())),
    )

    module.copy_blender_image_to_system_clipboard(image, scene)

    assert copied == [(str(temp_path), b"png")]
    assert not temp_path.exists()
