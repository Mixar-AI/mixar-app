# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Image Upscale's source FILE size limit comes from the catalog, up front.

The backend caps an ``image_upscale`` source at the catalog image input's
``max_size_mb`` (what its content screen can read whole). The client must
refuse a bigger source BEFORE any upload, naming that limit, for every source
kind — a file streamed from disk, a packed file's bytes and a re-encoded PNG —
and must read the number from the catalog (never 16 or 30 in code), failing
closed when the catalog does not state it.
"""

from pathlib import Path
from types import ModuleType, SimpleNamespace
import sys
import threading

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/scripts"))

from mixar.modules.testing.mock_bpy import install_bpy_mock  # noqa: E402

install_bpy_mock()

from mixar.modules.common.api.services import job_queue_service as jqs  # noqa: E402
from mixar.modules.common.job_queue.core.staged_image_job import StagedImageJob  # noqa: E402
from mixar.modules.moodboard.core import image_upscale_enqueue as enqueue  # noqa: E402

CATALOG_MODULE = "mixar.bootstrap.generation_catalog_cache"
MIB = 1024 * 1024


def _catalog(monkeypatch, **image):
    spec = {"name": "image", "kind": "image", "multiple": False,
            "max_pixels": 96_000_000, "max_output_pixels": 96_000_000,
            "upload_purpose": "image_upscale", **image}
    module = ModuleType(CATALOG_MODULE)
    module.get_service = lambda _key: {"input_spec": {"inputs": [spec]}}
    monkeypatch.setitem(sys.modules, CATALOG_MODULE, module)


def _file_image(path):
    return SimpleNamespace(
        name="photo.png", size=(64, 64), source='FILE', is_dirty=False,
        packed_file=None, filepath=str(path), filepath_raw=str(path),
    )


@pytest.fixture
def no_upload(monkeypatch):
    staged = []

    class Service:
        def stage_media(self, **kwargs):
            staged.append(kwargs)

    monkeypatch.setattr(jqs, "get_job_queue_service", lambda: Service())
    return staged


@pytest.fixture
def abspath(monkeypatch):
    import bpy

    monkeypatch.setattr(bpy.path, "abspath", lambda p: p, raising=False)


@pytest.mark.parametrize("limit_mb", [16, 5, 2.5])
def test_a_file_over_the_catalog_limit_is_refused_naming_it(
        monkeypatch, tmp_path, abspath, no_upload, limit_mb):
    _catalog(monkeypatch, max_size_mb=limit_mb)
    path = tmp_path / "photo.png"
    with open(path, "wb") as handle:  # sparse: no real 16 MB write
        handle.write(b"\x89PNG\r\n\x1a\n")
        handle.truncate(int(limit_mb * MIB) + 1)

    with pytest.raises(ValueError) as excinfo:
        enqueue.prepare_image_upscale_source(_file_image(path), {"upscale_factor": 2})

    assert f"Image Upscale takes files up to {limit_mb:g} MB" in str(excinfo.value)
    assert no_upload == []


def test_a_file_at_the_catalog_limit_streams_from_disk(monkeypatch, tmp_path, abspath):
    _catalog(monkeypatch, max_size_mb=16)
    path = tmp_path / "photo.png"
    with open(path, "wb") as handle:
        handle.truncate(16 * MIB)

    source, limits = enqueue.prepare_image_upscale_source(_file_image(path), {})

    assert source["filepath"] == str(path) and source["file_size_bytes"] == 16 * MIB
    assert limits["max_bytes"] == 16 * MIB


def test_packed_bytes_over_the_catalog_limit_are_refused(monkeypatch, no_upload):
    _catalog(monkeypatch, max_size_mb=1)
    data = b"\x89PNG\r\n\x1a\n" + b"\x00" * MIB
    image = SimpleNamespace(name="packed.png", size=(64, 64), source='FILE',
                            is_dirty=False, packed_file=SimpleNamespace(data=data))
    with pytest.raises(ValueError, match="up to 1 MB"):
        enqueue.prepare_image_upscale_source(image, {})
    assert no_upload == []


def test_a_re_encoded_png_over_the_catalog_limit_never_uploads(monkeypatch):
    _catalog(monkeypatch, max_size_mb=0.01)  # ~10 KB; 64x64 noise is ~16 KB
    flat = np.random.default_rng(3).random(64 * 64 * 4, dtype=np.float32)

    class Pixels:
        def __len__(self):
            return flat.size

        def foreach_get(self, out):
            out[:] = flat

    image = SimpleNamespace(name="edited", size=(64, 64), source='GENERATED',
                            is_dirty=True, packed_file=None, pixels=Pixels())
    source, _limits = enqueue.prepare_image_upscale_source(image, {})
    errors, sent = [], []

    class Service:
        def stage_media(self, **kwargs):
            out = {}

            def worker():
                try:
                    out["body"] = kwargs["body_factory"]()
                except ValueError as exc:
                    out["error"] = exc
            thread = threading.Thread(target=worker)
            thread.start()
            thread.join()
            if "error" in out:
                kwargs["on_error"](out["error"])
            else:
                sent.append(out["body"])

    monkeypatch.setattr(jqs, "get_job_queue_service", lambda: Service())
    StagedImageJob(feature_key="image_upscale", job_type="image_upscale",
                   source_input=source).submit(lambda *_: None, errors.append)

    assert sent == []
    assert len(errors) == 1 and "Image Upscale takes files up to 0.01 MB" in str(errors[0])


@pytest.mark.parametrize("image", [
    {"max_size_mb": None}, {}, {"max_size_mb": 0}, {"max_size_mb": "big"},
])
def test_a_catalog_without_a_size_limit_fails_closed(monkeypatch, image):
    _catalog(monkeypatch, **image)
    if image.get("max_size_mb", "") is None:
        image.pop("max_size_mb")
        _catalog(monkeypatch, **image)
    picture = SimpleNamespace(name="a.png", size=(64, 64))
    with pytest.raises(ValueError, match="catalog config is incomplete"):
        enqueue.prepare_image_upscale_source(picture, {})


def test_no_source_size_is_hardcoded():
    for name in ("image_upscale_enqueue.py", "image_upscale_catalog.py"):
        text = (ROOT / "src/scripts/mixar/modules/moodboard/core" / name).read_text()
        assert "16 *" not in text and "30 *" not in text, name
