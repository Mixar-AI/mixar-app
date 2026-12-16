# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The present's rendered frames: decoded off the main thread, drawn as a quad.

``assets/gift.webp`` is an animated WebP with alpha. A daemon thread owns the
Pillow decoder (never ``bpy``) and keeps a small window of upcoming frames as
float RGBA arrays, bottom row first as the GPU expects; the draw callback
uploads only the frame on screen into one texture, so memory stays at a few
frames however long the screen is open. Until a frame is ready the previous
one is held; if the asset cannot be decoded at all ``failed`` is set and the
session draws its procedural box instead.
"""

from __future__ import annotations

import os
import threading
from typing import Dict, Iterable, List, Optional, Tuple

from mixar.config.logging_config import get_logger

from .. import constants as C

logger = get_logger(__name__)

#: Frames kept decoded ahead of the one on screen.
LOOKAHEAD = 8
_KEEP = LOOKAHEAD + 4


def asset_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "assets", C.GIFT_ASSET)


class FrameStrip:
    """Background decoder for one animated image."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or asset_path()
        self.size: Tuple[int, int] = (0, 0)
        self.count = 0
        self.failed = False
        self._cond = threading.Condition()
        self._want: List[int] = []
        self._ready: Dict[int, object] = {}
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="buildmas-frames",
                                        daemon=True)
        self._thread.start()

    # -- main thread -----------------------------------------------------------

    @property
    def opened(self) -> bool:
        return self.count > 0

    def request(self, frames: Iterable[int]) -> None:
        """The frames needed next, soonest first."""
        want = [int(n) for n in frames]
        with self._cond:
            if want != self._want:
                self._want = want
                self._cond.notify()

    def take(self, n: int):
        """The decoded float RGBA array of frame *n*, or None if not ready."""
        with self._cond:
            return self._ready.get(int(n))

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._ready.clear()
            self._cond.notify()

    # -- worker ----------------------------------------------------------------

    def _run(self) -> None:
        try:
            import numpy as np
            from PIL import Image
            image = Image.open(self.path)
            count = int(getattr(image, "n_frames", 1))
            self.size = (int(image.width), int(image.height))
            self.count = count
        except Exception as exc:  # noqa: BLE001 — no Pillow/WebP, missing asset
            logger.warning("Build-mas: gift frames unavailable: %s", exc)
            self.failed = True
            return
        try:
            while True:
                with self._cond:
                    while not self._closed and all(n in self._ready for n in self._want
                                                   if 0 <= n < count):
                        self._cond.wait()
                    if self._closed:
                        return
                    todo = next(n for n in self._want
                                if 0 <= n < count and n not in self._ready)
                    keep = set(self._want)
                image.seek(todo)
                rgba = np.asarray(image.convert("RGBA"), dtype=np.float32)
                pixels = np.ascontiguousarray(rgba[::-1].reshape(-1)) * (1.0 / 255.0)
                with self._cond:
                    if self._closed:
                        return
                    self._ready[todo] = pixels
                    if len(self._ready) > _KEEP:
                        for old in [k for k in self._ready if k not in keep]:
                            del self._ready[old]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Build-mas: gift frame decode failed: %s", exc)
            self.failed = True
        finally:
            try:
                image.close()
            except Exception:  # noqa: BLE001
                pass


class GiftSprite:
    """Frame strip + the texture of the frame on screen (draw callbacks only)."""

    def __init__(self, strip: Optional[FrameStrip] = None) -> None:
        self.strip = strip or FrameStrip()
        self._tex = None
        self._tex_frame = -1

    @property
    def failed(self) -> bool:
        return self.strip.failed

    def ready(self) -> bool:
        return self._tex is not None

    def prefetch(self, frames: Iterable[int]) -> None:
        self.strip.request(frames)

    def texture(self, n: int):
        """GPU texture of frame *n*, or of the last frame shown until it is ready."""
        if n != self._tex_frame:
            pixels = self.strip.take(n)
            if pixels is not None:
                try:
                    import gpu
                    w, h = self.strip.size
                    buf = gpu.types.Buffer('FLOAT', w * h * 4, pixels)
                    tex = gpu.types.GPUTexture((w, h), format='RGBA32F', data=buf)
                    tex.filter_mode(True)
                    self._tex, self._tex_frame = tex, n
                except Exception as exc:  # noqa: BLE001 — no GPU context
                    logger.debug("Build-mas: frame upload failed: %s", exc)
        return self._tex

    def draw(self, n: int, corners: List[Tuple[float, float]], alpha: float) -> bool:
        """Draw frame *n* over the quad *corners* (bl, br, tr, tl). False if no frame."""
        tex = self.texture(n)
        if tex is None or alpha <= 0.0:
            return tex is not None
        try:
            import gpu
            from gpu_extras.batch import batch_for_shader
            shader = gpu.shader.from_builtin('IMAGE_COLOR')
            batch = batch_for_shader(
                shader, 'TRIS',
                {"pos": corners, "texCoord": ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))},
                indices=((0, 1, 2), (0, 2, 3)))
            gpu.state.blend_set('ALPHA')
            shader.bind()
            shader.uniform_sampler("image", tex)
            shader.uniform_float("color", (1.0, 1.0, 1.0, max(0.0, min(1.0, alpha))))
            batch.draw(shader)
            gpu.state.blend_set('NONE')
        except Exception as exc:  # noqa: BLE001
            logger.debug("Build-mas: frame draw failed: %s", exc)
        return True

    def close(self) -> None:
        self.strip.close()
        self._tex = None
        self._tex_frame = -1
