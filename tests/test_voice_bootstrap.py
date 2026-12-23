# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import importlib.util
from pathlib import Path
import sys
import threading
from unittest.mock import Mock

import pytest


@pytest.fixture
def bootstrap(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "src/scripts/mixar/bootstrap/voice_input.py"
    spec = importlib.util.spec_from_file_location("voice_bootstrap", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._permission_status = 0
    core = "mixar.modules.space_mixie_chat.core"
    deps = Mock()
    deps.voice.is_listening.return_value = False
    deps.get_server_url.return_value = "uat"
    deps.get_access_token.return_value = "token"
    from mixar.modules.auth.core import auth
    monkeypatch.setattr(auth, "get_access_token", deps.get_access_token)
    for name in [core, core + ".voice_input", "mixar.config.config"]:
        monkeypatch.setitem(sys.modules, name, deps)
    yield module, deps
    module.unregister()


@pytest.mark.parametrize("change", ["idle", "listening", "backend", "logout"])
def test_delayed_lookup_rechecks_state(bootstrap, change):
    module, deps = bootstrap
    release = threading.Event()
    main = threading.get_ident()

    def read():
        assert threading.get_ident() != main
        assert release.wait(3)
        return "" if change == "logout" else "token"

    deps.get_access_token.side_effect = read
    try:
        assert module._prepare() < 1
        assert module._prepare() < 1
        deps.voice.is_listening.return_value = change == "listening"
        if change == "backend":
            deps.get_server_url.return_value = "new"
    finally:
        release.set()
    module._pending[1].result(timeout=3)
    assert module._prepare() == 5
    deps.get_access_token.assert_called_once()
    if change == "idle":
        deps.warmup.prepare.assert_called_once_with("uat", "token")
    else:
        deps.warmup.prepare.assert_not_called()
    assert deps.warmup.shutdown.call_count == int(change == "logout")


def test_unregister_discards_pending_lookup(bootstrap):
    module, deps = bootstrap
    release = threading.Event()
    deps.get_access_token.side_effect = lambda: release.wait(3)
    try:
        module._prepare()
        module.unregister()
        assert module._pending is None and module._pool is None
        deps.warmup.prepare.assert_not_called()
    finally:
        release.set()


@pytest.mark.parametrize("change", ["logout", "switch", "rotation"])
def test_credential_change_after_read_discards_result(bootstrap, monkeypatch, change):
    from mixar.modules.auth.core import auth

    module, deps = bootstrap
    assert module._prepare() == 0.1
    assert module._pending[1].result(timeout=3) == "token"

    # Use the actual auth transitions with all credential storage stubbed.
    monkeypatch.setattr(auth, "_delete_persisted_refresh_attempt", lambda: True)
    for name in ("_last_refresh", "_pending_refresh", "_replaced_refresh_token", "_credential_generation"):
        monkeypatch.setattr(auth, name, getattr(auth, name))
    if change == "logout":
        monkeypatch.setattr(auth, "delete_access_token", lambda: True)
        monkeypatch.setattr(auth, "delete_refresh_token", lambda: True)
        assert auth.clear_credentials()
        deps.get_access_token.return_value = ""
    else:
        def store_access(value):
            deps.get_access_token.return_value = value
            return True

        monkeypatch.setattr(auth, "_credentials_snapshot", lambda: ("token", "old-refresh"))
        monkeypatch.setattr(auth, "store_access_token", store_access)
        monkeypatch.setattr(auth, "store_refresh_token", lambda value: True)
        if change == "switch":
            assert auth.store_login_token_pair("new-token", "new-refresh") == (True, None)
        else:
            monkeypatch.setattr(auth, "_last_refresh", None)
            monkeypatch.setattr(auth, "_load_persisted_refresh_attempt", lambda: (True, None))
            monkeypatch.setattr(auth, "_persist_refresh_attempt", lambda attempt: True)
            monkeypatch.setattr(auth, "get_server_url", deps.get_server_url)
            monkeypatch.setattr(auth, "auth_headers", lambda **kwargs: {})
            response = Mock(status_code=200)
            response.json.return_value = {"access_token": "new-token", "refresh_token": "new-refresh"}
            monkeypatch.setattr(auth.requests, "post", Mock(return_value=response))
            assert auth.refresh_access_token()["success"]

    module._prepare()
    deps.warmup.prepare.assert_not_called()
    deps.get_access_token.assert_called_once()
    deps.warmup.shutdown.assert_called_once()
    # The next cycle uses the new token, if any.
    assert module._prepare() == 0.1
    module._pending[1].result(timeout=3)
    module._prepare()
    if change != "logout":
        deps.warmup.prepare.assert_called_once_with("uat", "new-token")
    else:
        deps.warmup.prepare.assert_not_called()


def test_busy_refresh_lock_never_blocks_warmup(monkeypatch, bootstrap):
    from mixar.modules.auth.core import auth

    module, deps = bootstrap
    assert module._prepare() == 0.1
    module._pending[1].result(timeout=3)
    lock = Mock()
    lock.acquire.return_value = False
    monkeypatch.setattr(auth, "_refresh_lock", lock)
    assert module._prepare() == 5
    deps.warmup.prepare.assert_not_called()
    lock.acquire.assert_called_once_with(blocking=False)
    assert module._prepare() == 5
    assert module._pending is None
    deps.get_access_token.assert_called_once()
    lock.release.assert_not_called()


def test_signed_out_stops_before_reading_credentials(bootstrap, monkeypatch):
    from types import SimpleNamespace as NS
    module, deps = bootstrap
    wm = NS(mixie_chat_is_logged_in=False)
    monkeypatch.setattr(module.bpy.context, "window_manager", wm, raising=False)
    assert module._tick() is None
    deps.get_access_token.assert_not_called()
    deps.warmup.shutdown.assert_called_once()
