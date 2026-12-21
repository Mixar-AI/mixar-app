# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepare the model's JPEG off the UI thread. Local captures keep their PNG."""

import base64
import io
import threading
from concurrent.futures import Future

CODEC = "inspection_jpeg85_v1"
FINAL_CODEC = "final_preview_jpeg85_v1"
PNG_URL = "data:image/png;base64,"


def encode(pixels):
    """Optional wire fields only. A failed or larger encoding leaves PNG intact."""
    from PIL import Image

    with Image.open(io.BytesIO(base64.b64decode(pixels, validate=True))) as im:
        if im.format != "PNG" or max(im.size) > 1920:
            return {}
        # Match the server's pre-JPEG warning detector, including alpha handling.
        luma = im.convert("L").resize((64, 64)).tobytes()
        out = io.BytesIO()
        im.convert("RGB").save(out, format="JPEG", quality=85)
    jpeg = base64.b64encode(out.getvalue()).decode("ascii")
    sample = base64.b64encode(luma).decode("ascii")
    if len(jpeg) + len(sample) + 128 >= len(pixels):
        return {}
    return {"image_base64": jpeg, "image_mime": "image/jpeg",
            "inspection_codec": CODEC, "inspection_luma": sample}


def prepare(pixels):
    """Never touch bpy, the request or its socket on the encoder thread."""
    future = Future()

    def run():
        try:
            result = encode(pixels)
        except Exception:
            result = {}
        future.set_result(result)

    try:
        threading.Thread(target=run, name="MixarInspectionJPEG", daemon=True).start()
    except RuntimeError:
        future.set_result({})
    return future

def wire_pixels(result, requested, final):
    """Only the two preview reply shapes can opt in. Leave exports alone."""
    if (requested == CODEC and result.get("capture_method") == "native_async"
            and result.get("image_mime") == "image/png"):
        return result.get("image_base64")
    url = result.get("image_url")
    if (final == FINAL_CODEC and isinstance(url, str) and url.startswith(PNG_URL)
            and not result.get("image_base64")):
        return url[len(PNG_URL):]
    return None


def wire_copy(reply, encoded):
    """Called after local history consumed the original lossless pixels."""
    if not encoded:
        return reply
    if reply.get("image_url"):
        return {**reply, "image_url": "data:image/jpeg;base64," + encoded["image_base64"],
                "final_preview_codec": FINAL_CODEC, "preview_luma": encoded["inspection_luma"]}
    return {**reply, **encoded}
