# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The splash uses cached art at boot and revalidates off the main thread."""

from concurrent.futures import Future
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
import threading
from unittest.mock import MagicMock

from PIL import Image
import pytest
import requests

from mixar.bootstrap import splash_artwork as boot
from mixar.modules.common.updates.constants import SPLASH_ENV, SPLASH_MAX_BYTES
from mixar.modules.common.updates.core import splash

SERVER = "https://test.example.org"


def jpeg(size=(800, 450)):
    buf = BytesIO()
    Image.new("RGB", size, "green").save(buf, format="JPEG")
    return buf.getvalue()


def tag(data):
    return f'"{sha256(data).hexdigest()}"'


def response(data=b"", code=200, **headers):
    reply = requests.Response()
    reply.status_code = code
    reply.headers.update({"Content-Type": "image/jpeg", "ETag": tag(data), **headers})
    reply.raw = BytesIO(data)
    return reply


@pytest.fixture
def get(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(requests, "get", mock)
    return mock


def test_download_revalidate_and_reset(get, tmp_path):
    path = splash.cache_path(tmp_path, SERVER)
    assert path != splash.cache_path(tmp_path, "https://production.example.org")
    data = jpeg()
    get.return_value = response(data)
    assert splash.refresh(SERVER, path, {"X-Client-Version": "1.0.0"})
    assert path.read_bytes() == data
    args, kwargs = get.call_args
    assert args == (SERVER + "/api/v1/updates/splash",)
    assert kwargs["allow_redirects"] is False and kwargs["stream"]
    assert kwargs["headers"]["X-Client-Version"] == "1.0.0"
    assert "If-None-Match" not in kwargs["headers"]
    assert "Authorization" not in kwargs["headers"]
    stamp = path.stat().st_mtime_ns

    get.return_value = response(code=304)
    assert splash.refresh(SERVER, path, {}) is None
    assert get.call_args.kwargs["headers"]["If-None-Match"] == tag(data)
    assert path.stat().st_mtime_ns == stamp

    path.write_bytes(b"damaged")
    get.return_value = response(data)
    assert splash.refresh(SERVER, path, {})
    assert get.call_args.kwargs["headers"]["If-None-Match"] == tag(b"damaged")
    assert path.read_bytes() == data

    for _ in range(2):
        get.return_value = response(code=204)
        assert splash.refresh(SERVER, path, {}) is False
        assert not path.exists()


@pytest.mark.parametrize("code", [301, 403, 404, 429, 500, 503])
def test_unavailable_endpoint_preserves_art(get, tmp_path, code):
    path = tmp_path / "cached.jpg"
    data = jpeg()
    path.write_bytes(data)
    get.return_value = response(code=code)
    assert splash.refresh(SERVER, path, {}) is None
    assert path.read_bytes() == data


@pytest.mark.parametrize("make_reply", [
    lambda: response(b""),
    lambda: response(b"not a jpeg"),
    lambda: response(jpeg()[:-100]),
    lambda: response(jpeg((800, 800))),
    lambda: response(jpeg((256, 144))),
    lambda: response(jpeg((2576, 1449))),
    lambda: response(jpeg(), **{"Content-Type": "text/html"}),
    lambda: response(jpeg(), **{"Content-Encoding": "gzip"}),
    lambda: response(jpeg(), ETag=tag(b"other")),
    lambda: response(b"x" * (SPLASH_MAX_BYTES + 1)),
])
def test_untrusted_images_never_replace_cache(get, tmp_path, make_reply):
    path = tmp_path / "cached.jpg"
    data = jpeg()
    path.write_bytes(data)
    get.return_value = make_reply()
    with pytest.raises((ValueError, OSError)):
        splash.refresh(SERVER, path, {})
    assert path.read_bytes() == data
    assert list(tmp_path.iterdir()) == [path]


def test_failed_replace_preserves_old_file_and_cleans_staging(get, monkeypatch, tmp_path):
    path = tmp_path / "cached.jpg"
    path.write_bytes(b"old")
    get.return_value = response(jpeg())
    monkeypatch.setattr(os, "replace", MagicMock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        splash.refresh(SERVER, path, {})
    assert path.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [path]


@pytest.fixture
def profile(tmp_path, monkeypatch):
    timers = MagicMock()
    app = SimpleNamespace(background=False, online_access_override=False,
                          online_access=False, timers=timers)
    utils = SimpleNamespace(user_resource=lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(boot, "bpy", SimpleNamespace(app=app, utils=utils))
    monkeypatch.setattr(boot, "get_config", lambda: {"share_usage_data": False})
    monkeypatch.setattr(boot, "get_server_url", lambda: SERVER + "/")
    monkeypatch.setattr(boot, "client_version_headers", lambda: {"X-Client-Version": "4.5.15"})
    monkeypatch.delenv(SPLASH_ENV, raising=False)
    path = splash.cache_path(tmp_path, SERVER)
    path.parent.mkdir()
    yield path
    boot.unregister()
    os.environ.pop(SPLASH_ENV, None)


def test_slow_refresh_runs_off_thread_and_selects_only_on_completion(profile, get, refresh_workers):
    release = threading.Event()
    entered = threading.Event()

    def delayed_request(*args, **kwargs):
        assert threading.current_thread() is not threading.main_thread()
        entered.set()
        assert release.wait(5)
        return response(jpeg())

    get.side_effect = delayed_request
    boot.register()
    try:
        assert entered.wait(2)
        assert boot._complete() > 0
        assert SPLASH_ENV not in os.environ
        assert not profile.exists()
    finally:
        release.set()
    assert boot._pending[2].result(timeout=3)
    assert SPLASH_ENV not in os.environ
    assert boot._complete() is None
    assert Path(os.environ[SPLASH_ENV]) == profile
    assert get.call_args.kwargs["headers"]["x-telemetry-consent"] == "0"
    boot.unregister()
    assert SPLASH_ENV not in os.environ


def test_cache_is_selected_before_network_and_survives_timeout(profile, monkeypatch):
    profile.write_bytes(jpeg())
    pending = Future()
    monkeypatch.setattr(boot, "submit_refresh", lambda *args: pending)
    log = MagicMock()
    monkeypatch.setattr(boot, "log_network_failure", log)
    boot.register()
    assert os.environ[SPLASH_ENV] == str(profile)
    pending.set_exception(requests.Timeout("timeout"))
    assert boot._complete() is None
    log.assert_called_once()
    assert os.environ[SPLASH_ENV] == str(profile)
    assert profile.exists()


def test_external_overrides_and_background_jobs_are_untouched(profile, monkeypatch):
    profile.write_bytes(jpeg())
    submit = MagicMock()
    monkeypatch.setattr(boot, "submit_refresh", submit)
    monkeypatch.setenv(SPLASH_ENV, "/custom.jpg")
    boot.register()
    boot.unregister()
    assert os.environ[SPLASH_ENV] == "/custom.jpg"
    monkeypatch.delenv(SPLASH_ENV)
    boot.bpy.app.background = True
    boot.register()
    assert SPLASH_ENV not in os.environ
    boot.bpy.app.background = False
    boot.bpy.app.online_access_override = True
    boot.register()
    assert os.environ[SPLASH_ENV] == str(profile)
    submit.assert_not_called()


def test_white_label_keeps_its_own_artwork(profile, monkeypatch):
    profile.write_bytes(jpeg())
    monkeypatch.setattr(boot, "get_config", lambda: {"updates": {"channel": "metadome"}})
    submit = MagicMock()
    monkeypatch.setattr(boot, "submit_refresh", submit)
    boot.register()
    assert SPLASH_ENV not in os.environ
    submit.assert_not_called()


def test_shutdown_cannot_clobber_a_new_override(profile, monkeypatch):
    pending = Future()
    monkeypatch.setattr(boot, "submit_refresh", lambda *args: pending)
    boot.register()
    monkeypatch.setenv(SPLASH_ENV, "/another.jpg")
    pending.set_result(True)
    boot._complete()
    boot.unregister()
    assert os.environ[SPLASH_ENV] == "/another.jpg"


def test_reset_releases_only_the_managed_override(profile, monkeypatch):
    profile.write_bytes(jpeg())
    pending = Future()
    monkeypatch.setattr(boot, "submit_refresh", lambda *args: pending)
    boot.register()
    pending.set_result(False)
    boot._complete()
    assert SPLASH_ENV not in os.environ
