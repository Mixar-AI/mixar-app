# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""When the present opens, how it fails closed, and its wiring."""

import ast
import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import pytest

from mixar.modules.buildmas import constants as C
from mixar.modules.buildmas.core import flow

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "src/scripts/mixar/modules"


class FakeService:
    def __init__(self):
        self.offer_calls = []
        self.claim_calls = []

    def buildmas_offer_async(self, *, on_success, on_error):
        self.offer_calls.append((on_success, on_error))

    def buildmas_claim_async(self, *, on_success, on_error):
        self.claim_calls.append((on_success, on_error))


def ok(data):
    return SimpleNamespace(data={"status": "success", "data": data})


OFFER = {"active": True, "eligible": True, "kind": "subscriber", "amount": 50,
         "amount_label": "$50", "expires_at": "2026-12-31T23:59:00Z", "claimed": False}


@pytest.fixture
def env(monkeypatch, tmp_path):
    from mixar.modules.common.api import services
    service = FakeService()
    monkeypatch.setattr(services, "get_promotion_service", lambda: service)
    monkeypatch.setattr(flow, "_today", lambda: dt.date(2026, 12, 18))
    monkeypatch.setattr(flow, "_record_path", lambda: str(tmp_path / "buildmas.json"))
    monkeypatch.setattr(flow, "preview_mode", lambda: "")
    scheduled = []
    monkeypatch.setattr(flow, "_schedule_open", lambda token: scheduled.append(token))
    flow.clear()
    flow.set_showing(False)
    yield SimpleNamespace(service=service, scheduled=scheduled, tmp=tmp_path)
    flow.clear()
    flow.set_showing(False)


def test_guest_and_empty_identity_never_ask(env):
    assert not flow.maybe_show("", False)
    assert not flow.maybe_show("a@b.co", is_guest=True)
    assert env.service.offer_calls == []


def test_outside_the_window_never_asks(env, monkeypatch):
    monkeypatch.setattr(flow, "_today", lambda: dt.date(2027, 1, 2))
    assert not flow.maybe_show("a@b.co")
    assert env.service.offer_calls == []


def test_offer_schedules_the_present_and_blocks_the_tour(env):
    assert flow.maybe_show("a@b.co")
    assert flow.blocks_tour()
    on_success, _ = env.service.offer_calls[0]
    on_success(ok(OFFER))
    assert env.scheduled and flow.current_offer().amount == 50


@pytest.mark.parametrize("data", [
    {**OFFER, "claimed": True}, {**OFFER, "eligible": False}, {}, {"active": True},
])
def test_no_present_releases_the_tour(env, data):
    flow.maybe_show("a@b.co")
    env.service.offer_calls[0][0](ok(data))
    assert env.scheduled == []
    assert not flow.blocks_tour()


def test_error_fails_closed(env):
    flow.maybe_show("a@b.co")
    env.service.offer_calls[0][1](RuntimeError("404"))
    assert env.scheduled == [] and flow.current_offer() is None
    assert not flow.blocks_tour()


def test_seen_today_does_not_open_again(env):
    from mixar.modules.buildmas.core import record
    record.mark_shown(str(env.tmp / "buildmas.json"), "a@b.co", "2026-12-18")
    flow.maybe_show("a@b.co")
    env.service.offer_calls[0][0](ok(OFFER))
    assert env.scheduled == []


def test_logout_drops_a_late_answer(env):
    flow.maybe_show("a@b.co")
    on_success, _ = env.service.offer_calls[0]
    flow.clear()
    on_success(ok(OFFER))
    assert env.scheduled == [] and flow.current_offer() is None


def test_claim_reveals_the_granted_amount(env):
    flow.maybe_show("a@b.co")
    env.service.offer_calls[0][0](ok(OFFER))
    results = []
    flow.claim(lambda success, value: results.append((success, value)))
    env.service.claim_calls[0][0](ok({"claimed": True, "amount": 50,
                                      "amount_label": "$50"}))
    assert results[0][0] is True and results[0][1].claimed


def test_claim_that_does_not_grant_is_an_error(env):
    flow.maybe_show("a@b.co")
    env.service.offer_calls[0][0](ok(OFFER))
    results = []
    flow.claim(lambda success, value: results.append((success, value)))
    env.service.claim_calls[0][0](ok({"claimed": False}))
    assert results == [(False, "")]


def test_claim_server_message_for_conflict(env):
    flow.maybe_show("a@b.co")
    env.service.offer_calls[0][0](ok(OFFER))
    results = []
    flow.claim(lambda success, value: results.append((success, value)))
    err = SimpleNamespace(status_code=410, message="All gifts are claimed")
    env.service.claim_calls[0][1](err)
    assert results[0][0] is False and "All gifts" in results[0][1]


def test_tour_wait_is_bounded(env, monkeypatch):
    flow.maybe_show("a@b.co")
    clock = flow.time.monotonic() + C.TOUR_WAIT_LIMIT_S + 1.0
    monkeypatch.setattr(flow.time, "monotonic", lambda: clock)
    assert not flow.blocks_tour()


def test_preview_is_dev_only(monkeypatch):
    monkeypatch.setenv(C.PREVIEW_ENV, "1")
    import sys
    fake = SimpleNamespace(DEV_BYPASS_ALLOWED=False)
    monkeypatch.setitem(sys.modules, "mixar.config._build_env", fake)
    assert flow.preview_mode() == ""
    fake.DEV_BYPASS_ALLOWED = True
    assert flow.preview_mode() == "1"
    monkeypatch.setenv(C.PREVIEW_ENV, "fail")
    assert flow.preview_mode() == "fail"


# -- wiring (bpy is a mock: pinned at source level) --------------------------

def _source(rel):
    return (MODULES / rel).read_text(encoding="utf-8")


def test_sign_in_checks_the_present_before_the_tour():
    src = _source("space_mixie_chat/ui/operators/auth_ops.py")
    hooks = src[src.index("def _apply_account_hooks"):src.index("def _maybe_show_buildmas")]
    assert hooks.index("_maybe_show_buildmas(") < hooks.index("maybe_show_onboarding(")
    assert "is_guest" in hooks


def test_logout_clears_the_present():
    src = _source("space_mixie_chat/ui/operators/auth_ops.py")
    assert "buildmas_flow.clear()" in src


def test_tour_waits_for_the_present():
    src = _source("onboarding/core/__init__.py")
    fire = src[src.index("def _fire"):]
    assert fire.index("onboarding_can_start") < fire.index("blocks_tour()")


def test_operators_are_internal_and_preview_is_gated():
    tree = ast.parse(_source("buildmas/ui/operators/gift_ops.py"))
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    for name in ("MIXAR_OT_buildmas_gift", "MIXAR_OT_buildmas_preview"):
        body = ast.unparse(classes[name])
        assert "'INTERNAL'" in body
    assert "DEV_BYPASS_ALLOWED" in ast.unparse(classes["MIXAR_OT_buildmas_preview"])


def test_session_consumes_input_and_restores_the_island():
    src = _source("buildmas/core/session.py")
    handle = src[src.index("def handle_event"):src.index("# -- drawing")]
    assert 'return "RUNNING_MODAL"' in handle
    assert 'startswith("TIMER")' in handle
    stop = src[src.index("def stop"):src.index("def _minimise_bubble")]
    assert "draw_handler_remove" in stop and "_restore_bubble()" in stop
    assert "set_showing(False)" in stop


def test_no_module_file_over_500_lines():
    for path in (MODULES / "buildmas").rglob("*.py"):
        assert len(path.read_text(encoding="utf-8").splitlines()) <= 500, path
