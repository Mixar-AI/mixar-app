# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Public splash artwork. Network, image verification and writes run on a worker."""

from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from uuid import uuid4

import requests

from ..constants import SPLASH_ENDPOINT, SPLASH_MAX_BYTES


def cache_path(directory: str, server: str) -> Path:
    # Local development and released builds can share a Blender profile.
    origin = sha256(server.encode()).hexdigest()[:16]
    return Path(directory) / "splash" / f"{origin}.jpg"


def _etag(data: bytes) -> str:
    return f'"{sha256(data).hexdigest()}"'


def _cached_etag(path: Path) -> str | None:
    # A damaged file can never keep getting 304s for the original image.
    try:
        with path.open("rb") as stream:
            data = stream.read(SPLASH_MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    return _etag(data) if 0 < len(data) <= SPLASH_MAX_BYTES else None


def _verified_image(response) -> bytes:
    if response.headers.get("Content-Type", "").split(";")[0].strip().lower() != "image/jpeg":
        raise ValueError("Expected JPEG artwork")
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError("Unexpected artwork encoding")
    data = bytearray()
    for chunk in response.iter_content(64 * 1024):
        if len(data) + len(chunk) > SPLASH_MAX_BYTES:
            raise ValueError("Splash exceeds 2 MiB")
        data.extend(chunk)
    if not data or response.headers.get("ETag") != _etag(data):
        raise ValueError("Splash checksum mismatch")

    from PIL import Image

    with Image.open(BytesIO(data), formats=("JPEG",)) as image:
        w, h = image.size
        if not (800 <= w <= 2560 and h <= 1440 and abs(w * 9 - h * 16) <= 16):
            raise ValueError("Unexpected splash dimensions")
        image.load()
    return bytes(data)


def _replace(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Close before replace for Windows. Concurrent launches each own their staging file.
    staged = path.with_suffix(f".{uuid4().hex}.tmp")
    # Exclusive open also fails immediately on a read-only Windows profile.
    temp = staged.open("xb")
    try:
        with temp:
            temp.write(data)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def refresh(server: str, path: Path, headers: dict) -> bool | None:
    """True selects the file, False restores the bundle, None leaves selection alone."""
    headers = {**headers, "Accept": "image/jpeg", "Accept-Encoding": "identity"}
    current = _cached_etag(path)
    if current:
        headers["If-None-Match"] = current
    with requests.get(
        server + SPLASH_ENDPOINT, headers=headers, allow_redirects=False,
        stream=True, timeout=(3, 8),
    ) as response:
        if response.status_code == 204:
            path.unlink(missing_ok=True)
            return False
        if response.status_code != 200:
            # Includes 304 and 404 on a backend that predates the endpoint.
            return None
        data = _verified_image(response)
    _replace(path, data)
    return True
