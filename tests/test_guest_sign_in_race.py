# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A browser sign-in that finishes while a guest session is starting always wins.

The real startup check, guest request, credential fence and claiming wrapper
run against an in-memory store; the sign-in lands inside the guest's request.
"""

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

from mixar.modules.auth.core import auth, guest  # noqa: E402
from mixar.modules.space_mixie_chat.ui.operators import auth_ops  # noqa: E402


def _token(user):
    body = base64.urlsafe_b64encode(json.dumps({"sub": user}).encode()).decode().rstrip("=")
    return f"h.{body}.s"


GUEST, ACCOUNT = (_token("guest-id"), "guest-r"), (_token("account-id"), "account-r")


class _Response:
    headers = {}

    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


GUEST_ANSWERS = {
    "issued": _Response(201, {"access_token": GUEST[0], "refresh_token": GUEST[1]}),
    "rate limited": _Response(429, {"message": "Too many"}),
    "guests off": _Response(403, {"data": {"code": guest.GUEST_DISABLED_CODE}}),
    "timeout": guest.requests.exceptions.ReadTimeout("slow"),
}


@pytest.fixture
def app(monkeypatch):
    """The pair store, main-thread timers and window manager of one app run."""
    pair = {"access": "", "refresh": ""}
    monkeypatch.setattr(auth, "read_stored_pair", lambda: (pair["access"], pair["refresh"]))
    monkeypatch.setattr(auth_ops, "read_stored_pair", lambda: (pair["access"], pair["refresh"]))
    for name in ("access", "refresh"):
        monkeypatch.setattr(auth, f"get_{name}_token", lambda name=name: pair[name])
        monkeypatch.setattr(auth, f"store_{name}_token", lambda t, name=name: pair.__setitem__(name, t) or True)
    monkeypatch.setattr(auth, "_delete_persisted_refresh_attempt", lambda: True)
    monkeypatch.setattr(auth, "_replaced_refresh_token", "")
    monkeypatch.setattr(guest, "get_access_token", lambda: pair["access"])
    monkeypatch.setattr(guest, "get_device_id", lambda: "")
    monkeypatch.setattr(guest, "check_login_storage", lambda: True)
    config = {}
    monkeypatch.setattr(guest, "get_config", lambda: config)
    monkeypatch.setattr(guest, "add_config", config.__setitem__)
    for name, value in (("_is_guest", False), ("_email", ""), ("_created_user_id", None)):
        monkeypatch.setattr(guest, name, value)

    timers, applied, claims = [], [], []
    wm = SimpleNamespace(mixie_chat_is_logged_in=False, mixie_chat_login_error="")
    monkeypatch.setattr(auth_ops.bpy.app, "timers", SimpleNamespace(
        register=lambda fn, first_interval=0.0: timers.append((fn, first_interval)),
        is_registered=lambda fn: False, unregister=lambda fn: None), raising=False)
    monkeypatch.setattr(auth_ops.bpy, "context", SimpleNamespace(window_manager=wm, scene=None), raising=False)
    monkeypatch.setattr(auth_ops, "_guest_refusal", {})
    monkeypatch.setattr(auth_ops, "_guest_retry_backoff", 0.0)
    monkeypatch.setattr(auth_ops, "_auth_check_started", True)
    monkeypatch.setattr(auth_ops, "_mark_signed_out", lambda: applied.append("signed-out"))
    monkeypatch.setattr(auth_ops, "_reauthenticate", lambda: applied.append("browser"))
    monkeypatch.setattr(auth_ops, "_explain_guest_seat", lambda *a: applied.append("notice"))
    monkeypatch.setattr(auth_ops, "_apply_identity",
                        lambda wm, scene, info: applied.append(info["data"]["email"]) or info["data"]["is_guest"])
    for name in ("_apply_guest_claim", "_apply_account_hooks", "_capture_session_started"):
        monkeypatch.setattr(auth_ops, name, lambda *a, **k: None)

    def me():
        is_guest = pair["access"] == GUEST[0]
        return {"status": "success", "data": {"email": "guest@x" if is_guest else "user@x", "is_guest": is_guest}}

    monkeypatch.setattr(auth_ops, "get_user_info", me)
    monkeypatch.setattr(guest, "claim_guest", lambda token: claims.append(token) or {"claimed": True})
    monkeypatch.setattr(guest, "retry_pending_claim", lambda: {})

    def sign_in():
        return guest.sign_in(lambda: {"success": auth.store_login_token_pair(*ACCOUNT)[0]})

    def answer(kind, during=lambda: None):
        def post(*a, **k):
            during()
            response = GUEST_ANSWERS[kind]
            if isinstance(response, Exception):
                raise response
            return response
        monkeypatch.setattr(guest.requests, "post", post)

    def drain():
        while timers:
            fn, delay = timers.pop(0)
            if not delay:
                fn()

    return SimpleNamespace(pair=pair, wm=wm, timers=timers, applied=applied, claims=claims,
                           sign_in=sign_in, answer=answer, drain=drain)


def _account_kept(app):
    return (app.pair["access"], app.pair["refresh"]) == ACCOUNT


@pytest.mark.parametrize("kind", GUEST_ANSWERS)
def test_a_sign_in_during_the_guest_request_wins(app, kind):
    results = []
    app.answer(kind, during=lambda: results.append(app.sign_in()))
    auth_ops._auth_check_background()
    app.drain()
    assert _account_kept(app)
    # The check leaves the session to the sign-in: no guest, no "signed out", no retry.
    assert app.applied == [] and auth_ops._guest_retry_backoff == 0.0
    assert auth_ops._auth_check_started is False
    assert results[0]["switched_from_guest"] is False and app.claims == []


@pytest.mark.parametrize("kind", GUEST_ANSWERS)
def test_a_sign_in_before_the_result_is_applied_wins(app, kind):
    app.answer(kind)
    auth_ops._auth_check_background()
    result = app.sign_in()  # after the worker, before its main-thread timer
    app.drain()
    assert _account_kept(app)
    assert app.applied == [] and auth_ops._guest_retry_backoff == 0.0
    assert auth_ops._auth_check_started is False
    assert result["switched_from_guest"] is (kind == "issued")


def test_a_guest_seated_while_the_browser_is_open_is_claimed(app):
    app.answer("issued")

    def browser():
        auth_ops._auth_check_background()  # the guest retry, mid sign-in
        app.drain()
        guest.mark(True, "guest@x")
        return {"success": auth.store_login_token_pair(*ACCOUNT)[0]}

    result = guest.sign_in(browser)
    assert result["switched_from_guest"] is True and result["claimed_guest"] is True
    assert app.claims == ["guest-r"]
    assert (result["guest_user_id"], result["guest_email"]) == ("guest-id", "guest@x")


def test_a_saved_guest_checked_during_a_sign_in_is_not_applied(app):
    app.pair.update(access=GUEST[0], refresh=GUEST[1])
    real_me = auth_ops.get_user_info

    def me():
        info = real_me()
        app.sign_in()  # lands while /auth/me answers for the guest
        return info

    auth_ops.get_user_info = me  # restored by the fixture's monkeypatch
    auth_ops._auth_check_background()
    app.drain()
    assert _account_kept(app) and app.applied == []


def test_a_pair_another_mixar_stored_is_used(app):
    app.answer("issued", during=lambda: app.pair.update(access=ACCOUNT[0], refresh=ACCOUNT[1]))
    auth_ops._auth_check_background()
    app.drain()
    assert _account_kept(app) and app.applied == ["user@x"]
    assert app.wm.mixie_chat_is_logged_in is True


def test_a_new_user_still_becomes_a_guest(app):
    app.answer("issued")
    auth_ops._auth_check_background()
    app.drain()
    assert (app.pair["access"], app.pair["refresh"]) == GUEST
    assert app.applied == ["guest@x"] and app.wm.mixie_chat_is_logged_in is True


def test_a_guest_is_never_stored_over_an_unreadable_store(app, monkeypatch):
    def locked():
        raise RuntimeError("locked")

    monkeypatch.setattr(auth, "read_stored_pair", locked)
    assert auth.store_login_token_pair(*GUEST, guest=True) == (False, None)
    assert app.pair == {"access": "", "refresh": ""}
