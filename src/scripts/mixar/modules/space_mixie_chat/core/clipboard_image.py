# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read an image off the system clipboard into a temp PNG (per platform),
or the path of a copied file that pastes as a context file (a PDF).

Used by ``mixie_chat.paste_image``; kept free of ``bpy`` so the operator
decides where the file goes (Agent attachment, an island pane reference, or
a context-file chip).
"""

import os
import platform
import shutil
import subprocess
import uuid
from io import BytesIO
from urllib.parse import unquote, urlparse

from mixar.config.logging_config import get_logger
from mixar.modules.context_folder.constants import PASTE_FILE_SUFFIXES

from ..constants import MAX_IMAGE_SIZE_BYTES, SUPPORTED_IMAGE_FORMATS
from .image_utils import get_mixar_screenshots_dir

logger = get_logger(__name__)

# Try to import PIL for Windows clipboard BMP decoding
try:
    from PIL import Image as PILImage
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
    logger.warning("PIL/Pillow not available - image clipboard features disabled")


def _safe_remove(path):
    """Remove a file, ignoring errors if it doesn't exist."""
    try:
        os.remove(path)
    except OSError:
        pass


PASTE_FILE = "file"
PASTE_IMAGE = "image"


def read_clipboard_paste():
    """What a paste attaches (platform-specific), or None.

    ``(PASTE_FILE, path)`` when the clipboard holds a copied file whose
    suffix is in ``PASTE_FILE_SUFFIXES`` (a PDF from Finder, Explorer or a
    Linux file manager): the caller attaches the ORIGINAL file as a context
    file. The OS also offers such a file's icon as image data, which must
    never become the attachment. Otherwise ``(PASTE_IMAGE, temp_png)`` for
    image data on the clipboard.
    """
    system = platform.system()
    if system == 'Darwin':
        copied = _macos_get_file_url()
    elif system == 'Windows':
        copied = _win_copied_file()
    else:
        copied = _linux_copied_file()
    if (copied and os.path.splitext(copied)[1].lower() in PASTE_FILE_SUFFIXES
            and os.path.isfile(copied)):
        return PASTE_FILE, copied

    if system == 'Windows':
        image = _paste_windows(copied)
    elif system == 'Darwin':
        image = _paste_macos(_temp_png(), copied)
    else:
        image = _paste_linux(_temp_png())
    return (PASTE_IMAGE, image) if image else None


def _temp_png():
    return os.path.join(get_mixar_screenshots_dir(), f"mixie_paste_{uuid.uuid4().hex}.png")


def _paste_macos(temp_path, file_path):
    """macOS: Check clipboard for image data.

    Strategy:
    1. Check «class furl» (file URL, ``file_path``: the caller reads it) —
       when user copies a file from Finder, «class PNGf» returns the file's
       Finder icon, not the actual image. If the file URL points to a
       supported image format, use it.
    2. Fall back to «class PNGf» for actual image data (screenshots, etc).
    """
    # Step 1: Check if clipboard has a file URL pointing to a real image
    if file_path:
        ext = os.path.splitext(file_path)[1].lower()
        if ext in SUPPORTED_IMAGE_FORMATS and os.path.isfile(file_path):
            shutil.copy2(file_path, temp_path)
            return temp_path

    # Step 2: Try raw PNG data (screenshots, copied image content)
    escaped_path = temp_path.replace('\\', '\\\\').replace('"', '\\"')
    try:
        result = subprocess.run([
            'osascript', '-e',
            f'try\n'
            f'  set imgData to the clipboard as «class PNGf»\n'
            f'  set outFile to open for access POSIX file "{escaped_path}" '
            f'with write permission\n'
            f'  write imgData to outFile\n'
            f'  close access outFile\n'
            f'  return "success"\n'
            f'on error\n'
            f'  return "no_image"\n'
            f'end try'
        ], capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        logger.warning("osascript timed out reading clipboard")
        _safe_remove(temp_path)
        return None

    if result.stdout.strip() == 'success' and os.path.exists(temp_path):
        return temp_path
    _safe_remove(temp_path)
    return None


def _macos_get_file_url():
    """Get the POSIX file path from clipboard «class furl», if any.

    Returns the path string or None.
    """
    try:
        result = subprocess.run([
            'osascript', '-e',
            'try\n'
            '  set fileURL to the clipboard as «class furl»\n'
            '  return POSIX path of (fileURL as alias)\n'
            'on error\n'
            '  return ""\n'
            'end try'
        ], capture_output=True, text=True, timeout=3)
    except subprocess.TimeoutExpired:
        return None

    path = result.stdout.strip()
    if path and os.path.exists(path):
        return path
    return None


def _paste_windows(copied):
    """Read clipboard-owned bytes once. All disk I/O and encoding runs unlocked."""
    temp_path = None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        cf_png = user32.RegisterClipboardFormatW("PNG")
        cf_dib = 8
        png = cf_png and user32.IsClipboardFormatAvailable(cf_png)
        dib = HAS_PIL and user32.IsClipboardFormatAvailable(cf_dib)
        image_file = (copied and os.path.splitext(copied)[1].lower() in SUPPORTED_IMAGE_FORMATS
                      and os.path.isfile(copied))
        # Ordinary text pastes go through this operator too. Leave the
        # clipboard closed and avoid even creating the screenshots directory.
        if not (png or dib or image_file):
            return None

        data = None
        if png or (dib and not image_file):
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
            kernel32.GlobalSize.restype = ctypes.c_size_t
            user32.GetClipboardData.argtypes = [wintypes.UINT]
            user32.GetClipboardData.restype = ctypes.c_void_p
            if not user32.OpenClipboard(0):
                return None
            try:
                if png:
                    data = _win_read_global(user32, kernel32, cf_png)
                if not data and not image_file and dib:
                    png = False
                    data = _win_read_global(user32, kernel32, cf_dib)
            finally:
                user32.CloseClipboard()

        if not (data or image_file):
            return None
        temp_path = _temp_png()
        if data and png:
            with open(temp_path, 'wb') as f:
                f.write(data)
        elif image_file:
            shutil.copy2(copied, temp_path)
        else:
            return _win_dib_to_png(data, temp_path)
        return temp_path
    except Exception as e:
        if temp_path:
            _safe_remove(temp_path)
        logger.error(f"Windows clipboard access failed: {e}")
        return None


def _win_copied_file():
    """Windows: the first path of a file copied in Explorer (CF_HDROP), or None."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = ctypes.c_void_p
        if not user32.IsClipboardFormatAvailable(15):  # CF_HDROP
            return None
        if not user32.OpenClipboard(0):
            return None
        try:
            return _win_get_hdrop_path(user32)
        finally:
            user32.CloseClipboard()
    except Exception as e:  # noqa: BLE001 — a paste never raises on a clipboard quirk
        logger.debug(f"Windows clipboard file read failed: {e}")
        return None


def _win_read_global(user32, kernel32, fmt):
    """Read raw bytes from a clipboard format's global memory handle."""
    import ctypes

    handle = user32.GetClipboardData(fmt)
    if not handle:
        return None
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        return None
    try:
        size = kernel32.GlobalSize(handle)
        return ctypes.string_at(ptr, size) if size else None
    finally:
        kernel32.GlobalUnlock(handle)


def _win_get_hdrop_path(user32):
    """Extract the first file path from a CF_HDROP clipboard handle."""
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.windll.shell32
    shell32.DragQueryFileW.argtypes = [
        ctypes.c_void_p, wintypes.UINT,
        wintypes.LPWSTR, wintypes.UINT,
    ]
    shell32.DragQueryFileW.restype = wintypes.UINT

    handle = user32.GetClipboardData(15)  # CF_HDROP
    if not handle:
        return None

    num_files = shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
    if num_files < 1:
        return None

    buf_len = shell32.DragQueryFileW(handle, 0, None, 0) + 1
    buf = ctypes.create_unicode_buffer(buf_len)
    shell32.DragQueryFileW(handle, 0, buf, buf_len)
    return buf.value or None


def _win_dib_to_png(dib_data, temp_path):
    """Decode DIB directly, avoiding another full-size BMP allocation."""
    with PILImage.open(BytesIO(dib_data), formats=['DIB']) as img:
        img.save(temp_path, 'PNG', compress_level=1)
        # Keep the original compression as a fallback at the upload limit.
        if os.path.getsize(temp_path) > MAX_IMAGE_SIZE_BYTES:
            img.save(temp_path, 'PNG')
    return temp_path


def _paste_linux(temp_path):
    """Linux: grab image/png clipboard data via wl-paste (Wayland) or xclip (X11)."""
    xclip_cmd = ['xclip', '-selection', 'clipboard', '-target', 'image/png', '-o']
    if os.environ.get('WAYLAND_DISPLAY'):
        # Fall back to xclip for XWayland clipboards when wl-paste is missing.
        commands = (['wl-paste', '--type', 'image/png'], xclip_cmd)
    else:
        commands = (xclip_cmd,)

    for cmd in commands:
        try:
            result = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.debug(f"{cmd[0]} failed: {e}")
            continue
        if result.returncode == 0 and result.stdout:
            with open(temp_path, 'wb') as f:
                f.write(result.stdout)
            return temp_path
    return None


def _linux_copied_file():
    """Linux: the first local file a file manager copied (``text/uri-list``,
    offered by Nautilus, Dolphin, Thunar…), or None."""
    xclip_cmd = ['xclip', '-selection', 'clipboard', '-target', 'text/uri-list', '-o']
    if os.environ.get('WAYLAND_DISPLAY'):
        commands = (['wl-paste', '--type', 'text/uri-list'], xclip_cmd)
    else:
        commands = (xclip_cmd,)
    for cmd in commands:
        try:
            result = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.debug(f"{cmd[0]} failed: {e}")
            continue
        if result.returncode == 0 and result.stdout:
            return _first_local_file(result.stdout)
    return None


def _first_local_file(uri_list):
    """The first ``file://`` URI of a ``text/uri-list`` as a local path."""
    for line in uri_list.decode('utf-8', 'replace').splitlines():
        parsed = urlparse(line.strip())
        if parsed.scheme == 'file' and parsed.netloc in ('', 'localhost'):
            return unquote(parsed.path) or None
    return None
