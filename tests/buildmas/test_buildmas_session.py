# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The present screen's state machine and a full draw of every phase.

``gpu``/``blf`` are mocks here, so the draws only prove that every phase lays
out and builds its geometry without raising; the pixels are proven in-app.
"""

import datetime as dt
from types import SimpleNamespace

import pytest

from mixar.modules.buildmas import constants as C
from mixar.modules.buildmas.core import flow, offer as O, session as S

OFFER = O.Offer(kind="subscriber", amount=50, amount_label="$50",
                expires_at=dt.datetime(2026, 12, 31, 23, 59, tzinfo=dt.timezone.utc),
                claimed=False, gifter_name="", prompt="")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def run(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(S.time, "monotonic", clock)
    claims = []
    monkeypatch.setattr(flow, "claim", lambda done: claims.append(done))
    monkeypatch.setattr(flow, "mark_shown", lambda: None)
    sess = S.GiftSession(OFFER)
    sess.running = True
    sess._region = SimpleNamespace(x=0, y=0, tag_redraw=lambda: None)
    sess._window = SimpleNamespace(cursor_modal_set=lambda *_: None,
                                   cursor_modal_restore=lambda: None, scene=None)
    yield SimpleNamespace(s=sess, clock=clock, claims=claims)
    flow.set_showing(False)


def press(kind, x=0, y=0):
    return SimpleNamespace(type=kind, value="PRESS", mouse_x=x, mouse_y=y)


def test_three_tugs_open_and_claim(run):
    s = run.s
    for _ in range(C.CLICKS_TO_OPEN - 1):
        s.handle_event(press("SPACE"))
        assert s.phase == C.PHASE_IDLE
    s.handle_event(press("SPACE"))
    assert s.phase == C.PHASE_OPENING and len(run.claims) == 1


def test_rumble_lasts_at_least_the_minimum(run):
    s = run.s
    s._open()
    run.claims[0](True, OFFER._replace(claimed=True))
    s.tick()
    assert s.phase == C.PHASE_OPENING            # answered fast, still rumbling
    run.clock.now += C.MIN_RUMBLE_S + 0.01
    s.tick()
    assert s.phase == C.PHASE_BURST and s.offer.claimed
    run.clock.now += C.BURST_S + 0.01
    s.tick()
    assert s.phase == C.PHASE_REVEAL


def test_failed_claim_offers_retry(run):
    s = run.s
    s._open()
    run.claims[0](False, "All gifts are claimed")
    run.clock.now += C.MIN_RUMBLE_S + 0.01
    s.tick()
    assert s.phase == C.PHASE_ERROR and s.error_text == "All gifts are claimed"
    s.handle_event(press("RET"))
    assert s.phase == C.PHASE_OPENING and len(run.claims) == 2


def test_a_stale_claim_answer_is_ignored(run):
    s = run.s
    s._open()
    first = run.claims[0]
    s._open()                                   # retry superseded it
    first(True, OFFER._replace(claimed=True))
    run.clock.now += C.MIN_RUMBLE_S + 0.01
    s.tick()
    assert s.phase == C.PHASE_OPENING


def test_escape_closes_and_input_is_consumed(run):
    s = run.s
    assert s.handle_event(press("A")) == "RUNNING_MODAL"
    assert s.handle_event(SimpleNamespace(type="TIMER", value="NOTHING")) == "PASS_THROUGH"
    assert s.handle_event(press("ESC")) == "RUNNING_MODAL"
    assert not s.running and s.close_reason == "escape"


def test_clicks_hit_what_was_drawn(run):
    s = run.s
    s._draw(1600.0, 900.0)
    box = s._targets["box"]
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    s.handle_event(press("LEFTMOUSE", cx, cy))
    assert s.clicks == 1
    close = s._targets["close"]
    s.handle_event(press("LEFTMOUSE", close[0] + 2, close[1] + 2))
    assert not s.running and s.close_reason == "not_now"


@pytest.mark.parametrize("phase", [C.PHASE_IDLE, C.PHASE_OPENING, C.PHASE_BURST,
                                   C.PHASE_REVEAL, C.PHASE_ERROR])
@pytest.mark.parametrize("kind", ["subscriber", "friend"])
def test_every_phase_draws(run, phase, kind):
    s = run.s
    s.offer = OFFER._replace(kind=kind, gifter_name="Sam" if kind == "friend" else "")
    s.phase = phase
    s.t_rumble = s.t_burst = run.clock.now
    for dt_s in (0.0, 0.4, 1.0, 2.5):
        run.clock.now += dt_s
        s._draw(1440.0, 820.0)
    if phase == C.PHASE_REVEAL:
        assert {"build", "start"} <= set(s._targets)
    if phase == C.PHASE_ERROR:
        assert {"retry", "later", "close"} <= set(s._targets)
    if phase == C.PHASE_IDLE:
        assert {"box", "close"} <= set(s._targets)


def test_telemetry_is_two_allowlisted_enums(monkeypatch):
    from mixar.modules.common.analytics import promo_events
    sent = []
    monkeypatch.setattr(promo_events, "capture",
                        lambda event, props, context=None: sent.append((event, props)))
    promo_events.capture_buildmas_present("unwrapped", "subscriber")
    promo_events.capture_buildmas_present("dismissed", "vip")
    promo_events.capture_buildmas_present("anything else", "friend")
    assert sent == [
        ("promo.buildmas_present", {"stage": "unwrapped", "kind": "subscriber"}),
        ("promo.buildmas_present", {"stage": "dismissed", "kind": "other"}),
    ]
