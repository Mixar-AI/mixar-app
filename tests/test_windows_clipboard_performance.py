# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Windows paste must release the clipboard before touching the disk."""

import ctypes
from io import BytesIO
from unittest.mock import MagicMock

import pytest

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()
from mixar.modules.space_mixie_chat.core import clipboard_image as clipboard  # noqa: E402


@pytest.fixture
def windows(monkeypatch, tmp_path):
    dlls = MagicMock()
    monkeypatch.setattr(ctypes, 'windll', dlls, raising=False)
    user = dlls.user32
    user.RegisterClipboardFormatW.return_value = 99
    user.IsClipboardFormatAvailable.return_value = False
    user.OpenClipboard.return_value = True
    monkeypatch.setattr(clipboard, 'HAS_PIL', True)
    monkeypatch.setattr(clipboard, 'get_mixar_screenshots_dir', lambda: str(tmp_path))
    return user


def test_text_does_not_open_clipboard_or_create_temp_dir(windows, monkeypatch):
    monkeypatch.setattr(clipboard, 'get_mixar_screenshots_dir', lambda: pytest.fail('disk access'))
    assert clipboard._paste_windows(None) is None
    windows.OpenClipboard.assert_not_called()


@pytest.mark.parametrize('fmt', [8, 99])
def test_png_and_dib_only_hold_clipboard_for_the_byte_copy(windows, monkeypatch, tmp_path, fmt):
    windows.IsClipboardFormatAvailable.side_effect = lambda value: value == fmt
    output = tmp_path / 'image.png'

    def read(user, kernel, value):
        assert value == fmt
        user.OpenClipboard.assert_called_once()
        user.CloseClipboard.assert_not_called()
        return b'image bytes'

    def destination():
        windows.CloseClipboard.assert_called_once()
        return str(output)

    def convert(data, path):
        assert data == b'image bytes'
        output.write_bytes(b'converted')
        return path

    monkeypatch.setattr(clipboard, '_win_read_global', read)
    monkeypatch.setattr(clipboard, '_temp_png', destination)
    monkeypatch.setattr(clipboard, '_win_dib_to_png', convert)
    assert clipboard._paste_windows(None) == str(output)
    assert output.read_bytes() == (b'converted' if fmt == 8 else b'image bytes')


def test_file_drop_reuses_the_original_path_without_reopening(windows, tmp_path):
    image = tmp_path / 'from-explorer.png'
    image.write_bytes(b'copied')
    windows.IsClipboardFormatAvailable.side_effect = lambda value: value in (8, 15)
    result = clipboard._paste_windows(str(image))
    assert result != str(image)
    with open(result, 'rb') as pasted:
        assert pasted.read() == b'copied'
    windows.OpenClipboard.assert_not_called()


def test_failed_read_still_releases_clipboard(windows, monkeypatch):
    windows.IsClipboardFormatAvailable.return_value = True
    monkeypatch.setattr(clipboard, '_win_read_global', MagicMock(side_effect=OSError))
    assert clipboard._paste_windows(None) is None
    windows.CloseClipboard.assert_called_once()


def test_bitmap_round_trip_and_upload_size_fallback(tmp_path, monkeypatch):
    image = pytest.importorskip('PIL.Image')
    original = image.new('RGB', (101, 89), 'green')
    original.putpixel((1, 1), (3, 6, 9))
    dib = BytesIO()
    original.save(dib, 'DIB')
    baseline = BytesIO()
    original.save(baseline, 'PNG')
    monkeypatch.setattr(clipboard, 'MAX_IMAGE_SIZE_BYTES', len(baseline.getvalue()))
    path = tmp_path / 'pasted.png'
    clipboard._win_dib_to_png(dib.getvalue(), path)
    assert path.stat().st_size <= len(baseline.getvalue())
    with image.open(path) as pasted:
        assert pasted.tobytes() == original.tobytes()
