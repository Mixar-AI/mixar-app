# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Lossless PNG encoding of Blender pixel buffers, with no ``bpy``.

Reading pixels needs ``bpy`` and the main thread (one ``foreach_get`` into a
numpy buffer); converting and compressing them does not, and for a large image
it is the slow part (a 96 MP still is ~1.5 GB of floats and seconds of zlib).
Keeping the encode here lets callers run it on a worker thread.
"""

from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def float_pixels_to_rgba(flat, width: int, height: int):
    """Blender's bottom-up float RGBA buffer as a top-down ``(h, w, 4)`` uint8 array.

    Matches the old per-pixel ``int()`` truncation exactly (clip, scale, cast).
    """
    import numpy as np

    rgba = np.clip(flat * 255.0, 0.0, 255.0).astype(np.uint8)
    return rgba.reshape(height, width, 4)[::-1]


def _chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def encode_rgba_png(rgba) -> bytes:
    """8-bit RGBA PNG bytes from a top-down ``(height, width, 4)`` uint8 array."""
    import numpy as np

    height, width = int(rgba.shape[0]), int(rgba.shape[1])
    raw = np.zeros((height, 1 + width * 4), dtype=np.uint8)  # filter byte 0 per row
    raw[:, 1:] = rgba.reshape(height, width * 4)
    # Level 6 instead of 9: the payload is a network upload, and level 9
    # costs several times the CPU for a few percent smaller output.
    compressed = zlib.compress(raw.tobytes(), 6)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed)
            + _chunk(b"IEND", b""))


def float_pixels_to_png(flat, width: int, height: int) -> bytes:
    """PNG bytes for a Blender float RGBA buffer read with ``foreach_get``."""
    return encode_rgba_png(float_pixels_to_rgba(flat, width, height))
