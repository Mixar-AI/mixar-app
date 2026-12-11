# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Image Upscale re-encodes an edited/generated source OFF the main thread.

The operator (node Run / agent operator) only reads the pixels (one
``foreach_get``); the PNG convert + zlib encode — seconds for a large image —
runs in the upload's body factory on the HTTP worker thread, which never
touches ``bpy``. A PNG over the catalog's size limit is refused there, before
anything is sent, and the error reaches the job (and so the node) through the
upload's ``on_error``.
"""

from pathlib import Path
from types import SimpleNamespace
import io
import sys
import threading

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/scripts"))

from mixar.modules.testing.mock_bpy import install_bpy_mock  # noqa: E402

install_bpy_mock()

from mixar.modules.common.api.services import job_queue_service as jqs  # noqa: E402
from mixar.modules.common.job_queue.core import staged_image_job  # noqa: E402
from mixar.modules.common.job_queue.core.failure_info import apply_client_failure  # noqa: E402
from mixar.modules.common.job_queue.core.staged_image_job import StagedImageJob  # noqa: E402
from mixar.modules.common.utils import image_utils, png_encode  # noqa: E402
from mixar.modules.moodboard.core import image_upscale_enqueue as enqueue  # noqa: E402

LIMITS = {
    "max_bytes": 16 * 1024 * 1024, "max_pixels": 96_000_000,
    "max_output_pixels": 96_000_000, "upload_purpose": "image_upscale",
}


class _Pixels:
    def __init__(self, flat):
        self._flat = flat

    def __len__(self):
        return len(self._flat)

    def foreach_get(self, out):
        out[:] = self._flat


def _edited_image(width=3, height=2, flat=None):
    if flat is None:
        flat = np.linspace(0.0, 1.0, width * height * 4, dtype=np.float32)
    return SimpleNamespace(
        name="Edited.exr", size=(width, height), source='GENERATED', is_dirty=True,
        packed_file=None, filepath="", filepath_raw="", pixels=_Pixels(flat),
    )


@pytest.fixture
def encode_calls(monkeypatch):
    """Record which thread runs the PNG encode."""
    calls = []
    real = png_encode.float_pixels_to_png

    def recording(flat, width, height):
        calls.append(threading.current_thread())
        return real(flat, width, height)

    monkeypatch.setattr(png_encode, "float_pixels_to_png", recording)
    return calls


def _job(source):
    return StagedImageJob(
        feature_key="image_upscale", label="ImageUpscale: a", job_type="image_upscale",
        model="topaz-cgi", payload={"params": {}}, source_input=source,
        upload_purpose="image_upscale",
    )


def _on_worker(factory):
    """Run a body factory on another thread, as the HTTP executor does."""
    out = {}

    def run():
        try:
            out["body"] = factory()
        except Exception as exc:  # delivered to on_error by the client
            out["error"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    worker.join()
    return out


def test_the_operator_path_reads_pixels_and_never_encodes(monkeypatch, encode_calls):
    def no_main_thread_encode(_image):
        raise AssertionError("image_to_png_bytes ran inside the operator")

    monkeypatch.setattr(image_utils, "image_to_png_bytes", no_main_thread_encode)
    source = enqueue.build_source_input(_edited_image(), LIMITS)

    assert encode_calls == []
    assert "bytes" not in source and "filepath" not in source
    assert source["filename"] == "Edited.png" and source["mime_type"] == "image/png"
    assert source["pixels"].dtype == np.float32 and source["pixels"].size == 3 * 2 * 4
    assert (source["width"], source["height"]) == (3, 2)
    assert source["max_bytes"] == LIMITS["max_bytes"]
    assert "{limit} MB" in source["too_large_message"]


def test_the_png_is_encoded_on_the_upload_worker_and_uploaded(monkeypatch, encode_calls):
    flat = np.zeros(2 * 2 * 4, dtype=np.float32)
    flat[:4] = (1.0, 0.0, 0.0, 1.0)  # Blender's first pixel is BOTTOM-left
    source = enqueue.build_source_input(_edited_image(2, 2, flat), LIMITS)
    staged, calls = {}, []

    class Service:
        def stage_media(self, **kwargs):
            staged.update(kwargs)
            # The encode has not run yet: only the worker runs the factory.
            assert encode_calls == []
            out = _on_worker(kwargs["body_factory"])
            staged["png"] = out["body"].read()
            kwargs["on_success"](SimpleNamespace(data={"data": {"s3_key": "k/2x2/a.png"}}))

        def enqueue(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(jqs, "get_job_queue_service", lambda: Service())
    # The worker must never touch bpy: make any access explode.
    monkeypatch.setitem(sys.modules, "bpy", None)
    job = _job(source)
    job.submit(lambda *_: None, lambda exc: calls.append(("error", exc)))

    assert len(encode_calls) == 1 and encode_calls[0] is not threading.main_thread()
    assert staged["content_length"] is None  # sized by the worker, not guessed
    assert staged["purpose"] == "image_upscale" and staged["filename"] == "Edited.png"
    image = Image.open(io.BytesIO(staged["png"]))
    assert image.size == (2, 2) and image.getpixel((0, 1)) == (255, 0, 0, 255)
    assert calls == [{**calls[0], "payload": {"params": {}, "image_s3_key": "k/2x2/a.png"}}]
    assert job.source_input == {} and job._png_factory is None


def test_an_oversize_png_is_refused_before_upload_and_reaches_the_job(monkeypatch):
    rng = np.random.default_rng(7)
    flat = rng.random(64 * 64 * 4, dtype=np.float32)  # noise: incompressible
    limits = dict(LIMITS, max_bytes=8 * 1024)
    source = enqueue.build_source_input(_edited_image(64, 64, flat), limits)
    errors, sent = [], []

    class Service:
        def stage_media(self, **kwargs):
            out = _on_worker(kwargs["body_factory"])
            if "error" in out:
                kwargs["on_error"](out["error"])
                return
            sent.append(out["body"])

    monkeypatch.setattr(jqs, "get_job_queue_service", lambda: Service())
    job = _job(source)
    job.submit(lambda *_: None, errors.append)

    assert sent == []
    (error,) = errors
    assert isinstance(error, ValueError)
    assert "Image Upscale takes files up to 0.0078125 MB" in str(error)
    apply_client_failure(job, error, stage="submit")
    assert job.user_message == str(error)  # what the node and the agent show


def test_a_retried_submit_reuses_the_one_encode(monkeypatch, encode_calls):
    source = enqueue.build_source_input(_edited_image(), LIMITS)
    attempts = []

    class Service:
        def stage_media(self, **kwargs):
            attempts.append(_on_worker(kwargs["body_factory"])["body"].read())
            if len(attempts) == 1:
                kwargs["on_error"](TimeoutError("staging timed out"))

    monkeypatch.setattr(jqs, "get_job_queue_service", lambda: Service())
    job = _job(source)
    job.submit(lambda *_: None, lambda _exc: None)
    job.submit(lambda *_: None, lambda _exc: None)

    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert len(encode_calls) == 1
    assert "pixels" not in job.source_input  # one copy: the factory's


def test_stage_media_sends_no_content_length_for_a_worker_sized_body(monkeypatch):
    monkeypatch.setattr(jqs, "get_access_token", lambda: "token")
    posted = []

    class Client:
        def post_async(self, endpoint, **kwargs):
            posted.append(kwargs)
            return "request-1"

    jqs.JobQueueService(Client()).stage_media(
        media_kind="image", filename="a.png", content_type="image/png",
        content_length=None, body_factory=lambda: io.BytesIO(b"x"),
        purpose="image_upscale",
    )
    assert posted[0]["headers"] == {"Content-Type": "image/png", "X-File-Name": "a.png"}


def test_staged_job_module_never_imports_bpy():
    source = Path(staged_image_job.__file__).read_text(encoding="utf-8")
    encoder = Path(png_encode.__file__).read_text(encoding="utf-8")
    for text in (source, encoder):
        assert "import bpy" not in text and "from bpy" not in text
