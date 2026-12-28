# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""RestrictedUrllib.prefetch — concurrent, allowlist-gated bulk downloads.

Agent scripts run on Blender's main thread; sequential multi-MB GETs for a
texture/asset set froze the app past the backend tool timeout. prefetch keeps
the same security boundary as urlopen (scheme + host gate per URL, paths-only
results) while the threads live outside the sandbox namespace.
"""

import importlib.util
from pathlib import Path
import tempfile
import io
from types import SimpleNamespace
import urllib.request

import pytest
from mixar.modules.common.agent_execution import asset_cache, asset_cache_directory

_SANDBOX_MODULES = (
    Path(__file__).parents[1]
    / "src/scripts/mixar/modules/space_mixie_chat/core/sandbox_modules.py"
)


def _load_sandbox_modules():
    spec = importlib.util.spec_from_file_location("sandbox_modules_under_test", _SANDBOX_MODULES)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(asset_cache_directory.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(asset_cache, "_DIRECTORY", None)


_FakeResponse = io.BytesIO


@pytest.fixture
def transport(monkeypatch):
    """``transport(payloads)`` -> the urllib of a script. It has no opener to
    assign, so the network is replaced where it is opened."""

    def build(payloads):
        def fake_open(url, timeout=120):
            build.calls.append(url)
            if url in payloads:
                return _FakeResponse(payloads[url])
            raise OSError("connection refused")

        monkeypatch.setattr(urllib.request, "build_opener", lambda *_handlers: SimpleNamespace(open=fake_open))
        return _load_sandbox_modules().RestrictedUrllib()

    build.calls = []
    return build


def test_prefetch_downloads_allowed_urls_to_temp_paths(transport):
    urls = [
        "https://bucket.s3.amazonaws.com/a.png",
        "https://bucket.s3.amazonaws.com/b.png",
    ]
    restricted = transport({urls[0]: b"aaa", urls[1]: b"bbb"})

    out = restricted.prefetch(urls)

    assert set(out) == set(urls)
    tmp = tempfile.gettempdir()
    for url, payload in ((urls[0], b"aaa"), (urls[1], b"bbb")):
        path = out[url]
        assert path is not None and path.startswith(tmp)
        with open(path, "rb") as fh:
            assert fh.read() == payload


def test_prefetch_refuses_disallowed_hosts_and_schemes_per_url(transport):
    good = "https://bucket.s3.amazonaws.com/ok.png"
    restricted = transport({good: b"ok"})

    out = restricted.prefetch(
        [
            good,
            "https://evil.example.com/steal.png",
            "file://amazonaws.com/etc/passwd",
        ]
    )

    assert out[good] is not None
    assert out["https://evil.example.com/steal.png"] is None
    assert out["file://amazonaws.com/etc/passwd"] is None


def test_prefetch_maps_failed_downloads_to_none_without_raising(transport):
    good = "https://bucket.s3.amazonaws.com/ok.png"
    missing = "https://bucket.s3.amazonaws.com/missing.png"
    restricted = transport({good: b"ok"})

    out = restricted.prefetch([good, missing])

    assert out[good] is not None
    assert out[missing] is None


def test_prefetch_caps_batch_and_dedupes(transport):
    url = "https://bucket.s3.amazonaws.com/dup.png"
    restricted = transport({url: b"x"})

    out = restricted.prefetch([url] * 50)

    assert transport.calls == [url]
    assert out[url] is not None


def test_urlopen_gate_unchanged(transport):
    restricted = transport({})
    try:
        restricted.urlopen("https://evil.example.com/x")
        raise AssertionError("expected PermissionError")
    except PermissionError:
        pass
    assert transport.calls == []
