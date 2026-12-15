# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build-mas offer parsing, show rules, countdown, count-up and the record."""

import datetime as dt
import json
from types import SimpleNamespace

import pytest

from mixar.modules.buildmas import constants as C
from mixar.modules.buildmas.core import offer as O
from mixar.modules.buildmas.core import record, texts

UTC = dt.timezone.utc
EXPIRES = "2026-12-31T23:59:00Z"


def payload(**over):
    data = {"active": True, "eligible": True, "kind": "subscriber", "amount": 50,
            "amount_label": "$50", "expires_at": EXPIRES, "claimed": False}
    data.update(over)
    return data


def test_parse_full_offer():
    offer = O.parse_offer(payload())
    assert offer.kind == C.KIND_SUBSCRIBER
    assert offer.amount == 50 and offer.amount_label == "$50"
    assert offer.expires_at == dt.datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    assert offer.claimed is False


@pytest.mark.parametrize("over", [
    {"active": False}, {"eligible": False}, {"active": "true"},
    {"kind": "vip"}, {"amount": 0}, {"amount": "lots"}, {"amount": -5},
])
def test_parse_fails_closed(over):
    assert O.parse_offer(payload(**over)) is None


def test_parse_rejects_non_dict_and_missing_fields():
    assert O.parse_offer(None) is None
    assert O.parse_offer([]) is None
    assert O.parse_offer({}) is None


def test_parse_friend_and_label_fallback():
    offer = O.parse_offer(payload(kind="friend", amount=10, amount_label="",
                                  gifter_name="  Priya  "))
    assert offer.kind == C.KIND_FRIEND
    assert offer.amount_label == "$10"
    assert offer.gifter_name == "Priya"


def test_unwrap_envelope():
    resp = SimpleNamespace(data={"status": "success", "data": payload()})
    assert O.unwrap(resp)["amount"] == 50
    assert O.unwrap(SimpleNamespace(data=None)) == {}


def test_apply_claim_shows_what_the_backend_granted():
    offer = O.parse_offer(payload())
    granted = O.apply_claim(offer, {"claimed": True, "amount": 40, "amount_label": "$40"})
    assert granted.claimed and granted.amount == 40 and granted.amount_label == "$40"
    same = O.apply_claim(offer, {"claimed": True})
    assert same.amount == 50 and same.amount_label == "$50"
    assert O.apply_claim(offer, {"claimed": False}) is None
    assert O.apply_claim(offer, {}) is None


def test_should_show_rules():
    offer = O.parse_offer(payload())
    day = dt.date(2026, 12, 18)
    now = dt.datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
    assert O.should_show(offer, day, "", now)
    assert not O.should_show(offer, day, "2026-12-18", now)       # seen today
    assert O.should_show(offer, day, "2026-12-17", now)           # seen yesterday
    assert not O.should_show(offer._replace(claimed=True), day, "", now)
    assert not O.should_show(None, day, "", now)
    assert not O.should_show(offer, dt.date(2027, 1, 1), "", now)  # stale build
    assert not O.should_show(offer, dt.date(2026, 11, 30), "", now)
    melted = dt.datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    assert not O.should_show(offer, dt.date(2026, 12, 31), "", melted)


def test_countdown():
    exp = dt.datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    assert O.countdown(exp, dt.datetime(2026, 12, 15, 19, 47, tzinfo=UTC)) == (16, 4, 12)
    assert O.countdown(exp, exp) is None
    assert O.countdown(None, exp) is None


def test_count_up_and_amount_text():
    offer = O.parse_offer(payload())
    assert O.count_up(50, 0.0) == 0 and O.count_up(50, 1.0) == 50
    assert 0 < O.count_up(50, 0.5) < 50
    assert O.amount_text(offer, 37) == "$37"
    euros = offer._replace(amount_label="€50")
    assert O.amount_text(euros, 12) == "€12"
    credits = offer._replace(amount=5000, amount_label="5,000 credits")
    assert O.amount_text(credits, 12) == "5,000 credits"


def test_daily_prompt_every_day_and_default():
    for day in range(17, 32):
        assert O.prompt_key(dt.date(2026, 12, day)) == (12, day)
    assert O.prompt_key(dt.date(2026, 12, 16)) == C.DEFAULT_PROMPT


def test_texts_follow_the_offer():
    sub = O.parse_offer(payload())
    friend = O.parse_offer(payload(kind="friend", gifter_name="Sam"))
    assert "Sam" in texts.headline(friend)
    assert texts.contest_line(sub, dt.date(2026, 12, 23))
    assert texts.contest_line(sub, dt.date(2026, 12, 24)) == ""
    assert texts.contest_line(friend, dt.date(2026, 12, 18)) == ""
    melt = texts.melt_line(sub, dt.datetime(2026, 12, 15, 19, 47, tzinfo=UTC))
    assert "16d 4h 12m" in melt
    last = texts.melt_line(sub, dt.datetime(2026, 12, 31, 21, 0, tzinfo=UTC))
    assert "2h 59m" in last
    # The composer gets the untranslated prompt; a server prompt wins.
    assert "snowball" in texts.prompt_for_agent(sub, dt.date(2026, 12, 17))
    assert "igloo" in texts.prompt_for_agent(sub._replace(prompt="An igloo maze"),
                                             dt.date(2026, 12, 17))


def test_record_roundtrip_is_hashed(tmp_path):
    path = str(tmp_path / "mixar" / "buildmas.json")
    assert record.last_shown(path, "a@b.co") == ""
    assert record.mark_shown(path, "A@B.co", "2026-12-17")
    assert record.last_shown(path, "a@b.co") == "2026-12-17"
    assert record.last_shown(path, "other@b.co") == ""
    raw = open(path, encoding="utf-8").read()
    assert "@" not in raw and "a@b.co" not in raw
    assert isinstance(json.loads(raw), dict)


def test_record_survives_garbage(tmp_path):
    path = tmp_path / "buildmas.json"
    path.write_text("{not json", encoding="utf-8")
    assert record.last_shown(str(path), "a@b.co") == ""
    assert record.mark_shown(str(path), "a@b.co", "2026-12-20")
    assert record.last_shown(str(path), "a@b.co") == "2026-12-20"
