# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Gift credits on the account card.

`GET /subscriptions/status` may carry two optional fields:
`gift_credits_remaining` (already inside `balance_cents` and
`bonus_credits_remaining`) and `gift_credits_expire_at` (ISO-8601 UTC or
null). With a gift left the card adds two muted lines under the balance;
an older backend sends neither field and the card must read exactly as
before. The card is drawn in C++, so the Python twins here and the native
format strings are pinned against each other.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from mixar.modules.common.usage.core import poller, state

REPO_ROOT = Path(__file__).resolve().parents[1]
CARD_CC = REPO_ROOT / "src/source/blender/editors/interface/interface_mixar_profile_card.cc"
USAGE_PROPS_PY = (
    REPO_ROOT / "src/scripts/mixar/modules/common/usage/ui/properties/usage_props.py"
)

EXPIRY = "2026-12-28T23:59:00Z"
NOTE = "Only for Mixie Agent and generations"


def _payload(**overrides):
    """A `/subscriptions/status` success envelope, as an older backend sends it."""
    data = {
        "plan_slug": "pro",
        "plan_name": "Pro",
        "billing_interval": "monthly",
        "credits_per_month": 10000,
        "balance_cents": 6800,
        "monthly_credits_remaining": 4800,
        "bonus_credits_remaining": 2000,
        "days_left": 18,
        "subscription_expires_at": None,
    }
    data.update(overrides)
    return {"status": "success", "data": data}


def _snap(**overrides):
    return state.snapshot_from_payload(_payload(**overrides), now=100.0)


@pytest.fixture(autouse=True)
def _reset_state():
    state.clear()
    yield
    state.clear()


class TestParsing:
    def test_absent_fields_leave_every_figure_unchanged(self):
        info = state.build_snapshot_dict(_snap())
        assert info["gift"] == "" and info["gift_note"] == ""
        assert info["gift_remaining"] == 0 and info["gift_expires"] == ""
        assert info["label"] == "6,800 credits"
        assert info["breakdown"] == "4,800 monthly · 2,000 bonus"
        assert info["credits_remaining"] == 6800
        assert info["bonus_remaining"] == 2000

    def test_gift_fields_change_nothing_else(self):
        """The gift is already inside the balance and bonus figures."""
        plain = state.build_snapshot_dict(_snap())
        gifted = state.build_snapshot_dict(
            _snap(gift_credits_remaining=1500, gift_credits_expire_at=EXPIRY)
        )
        for key in ("label", "breakdown", "credits_remaining", "monthly_remaining",
                    "bonus_remaining", "can_top_up", "cycle", "plan_name"):
            assert gifted[key] == plain[key], key

    def test_parses_count_and_utc_short_date(self):
        snap = _snap(gift_credits_remaining=4000, gift_credits_expire_at=EXPIRY)
        assert snap.gift_remaining == 4000
        assert snap.gift_expires == "Dec 28"

    @pytest.mark.parametrize(
        ("stamp", "expected"),
        [
            ("2026-12-28T23:59:00Z", "Dec 28"),  # last minute of the UTC day
            ("2026-12-28T23:59:59.999999+00:00", "Dec 28"),
            ("2026-12-29T01:30:00+05:30", "Dec 28"),  # IST next day, UTC Dec 28
            ("2026-12-28T20:00:00-08:00", "Dec 29"),  # PST Dec 28, UTC Dec 29
            ("2027-01-05T00:00:00Z", "Jan 5"),  # no zero padding
            ("2026-12-28T23:59:00", "Dec 28"),  # naive = UTC by contract
            ("2026-12-28", "Dec 28"),
        ],
    )
    def test_date_is_the_utc_calendar_day(self, stamp, expected):
        snap = _snap(gift_credits_remaining=10, gift_credits_expire_at=stamp)
        assert snap.gift_expires == expected

    @pytest.mark.parametrize(
        "bad",
        [None, "", "   ", "not-a-date", "2026-13-40T00:00:00Z", 12345, 1.5,
         {"date": "2026-12-28"}, ["2026-12-28"],
         "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"],
    )
    def test_malformed_date_never_raises_and_drops_the_date(self, bad):
        snap = _snap(gift_credits_remaining=500, gift_credits_expire_at=bad)
        assert snap.gift_remaining == 500
        assert snap.gift_expires == ""
        assert state.format_gift_label(snap) == "500 gift credits"

    @pytest.mark.parametrize("bad", ["lots", None, -50, [], {}, float("inf"), float("nan")])
    def test_malformed_count_means_no_gift(self, bad):
        snap = _snap(gift_credits_remaining=bad, gift_credits_expire_at=EXPIRY)
        assert snap.gift_remaining == 0
        assert state.format_gift_label(snap) == ""
        assert state.format_gift_note_label(snap) == ""

    def test_free_tier_and_empty_carry_no_gift(self):
        for snap in (state.snapshot_free_tier(now=1.0), state.EMPTY):
            assert snap.gift_remaining == 0 and snap.gift_expires == ""
            assert state.format_gift_label(snap) == ""

    def test_failed_refresh_keeps_the_previous_gift(self):
        state.set_snapshot(_snap(gift_credits_remaining=4000, gift_credits_expire_at=EXPIRY))
        snap = state.snapshot_error("Connection refused")
        assert snap.gift_remaining == 4000
        assert snap.gift_expires == "Dec 28"


class TestLabels:
    @pytest.mark.parametrize(
        ("count", "stamp", "expected"),
        [
            (4000, EXPIRY, "4,000 gift credits · expire Dec 28"),
            (1, EXPIRY, "1 gift credit · expires Dec 28"),
            (4000, None, "4,000 gift credits"),
            (1, None, "1 gift credit"),
            (0, EXPIRY, ""),
        ],
    )
    def test_gift_line(self, count, stamp, expected):
        snap = _snap(gift_credits_remaining=count, gift_credits_expire_at=stamp)
        assert state.format_gift_label(snap) == expected

    def test_note_only_with_a_gift(self):
        assert state.format_gift_note_label(_snap(gift_credits_remaining=1)) == NOTE
        assert state.format_gift_note_label(_snap(gift_credits_remaining=0)) == ""
        assert state.format_gift_note_label(_snap()) == ""

    def test_snapshot_dict_carries_both_lines(self):
        state.set_snapshot(_snap(gift_credits_remaining=4000, gift_credits_expire_at=EXPIRY))
        info = state.build_snapshot_dict()
        assert info["gift"] == "4,000 gift credits · expire Dec 28"
        assert info["gift_note"] == NOTE
        assert info["gift_remaining"] == 4000
        assert info["gift_expires"] == "Dec 28"


class TestRnaMirror:
    """The C++ card reads only WindowManager RNA."""

    @staticmethod
    def _mirror(monkeypatch, snapshot):
        wm = SimpleNamespace()
        monkeypatch.setattr(
            poller, "bpy", SimpleNamespace(context=SimpleNamespace(window_manager=wm))
        )
        poller._mirror_to_rna(snapshot)
        return wm

    def test_poller_mirrors_the_gift(self, monkeypatch):
        wm = self._mirror(
            monkeypatch, _snap(gift_credits_remaining=4000, gift_credits_expire_at=EXPIRY)
        )
        assert wm.mixar_usage_gift_remaining == 4000
        assert wm.mixar_usage_gift_expires == "Dec 28"
        assert wm.mixar_usage_credits_remaining == 6800

    def test_logout_and_free_tier_reset_the_gift(self, monkeypatch):
        for snapshot in (state.EMPTY, state.snapshot_free_tier(now=1.0)):
            wm = self._mirror(monkeypatch, snapshot)
            assert wm.mixar_usage_gift_remaining == 0
            assert wm.mixar_usage_gift_expires == ""

    def test_properties_are_session_only_window_manager_values(self):
        source = USAGE_PROPS_PY.read_text(encoding="utf-8")
        for name in ("mixar_usage_gift_remaining", "mixar_usage_gift_expires"):
            assert 'wm.%s = ' % name in source, name
            assert 'session_value("%s"' % name in source, name


class TestNativeCard:
    @staticmethod
    def _card():
        return CARD_CC.read_text(encoding="utf-8")

    @staticmethod
    def _gift_block(card):
        start = card.index("if (info.gift_remaining > 0) {")
        return card[start:card.index("\n  }\n", start)]

    def test_native_strings_match_the_python_twins(self):
        """Python's `{count}` / `{date}` templates and the card's `%s`
        formats are one sentence each; a reworded side drifts silently."""
        block = self._gift_block(self._card())
        native = set(re.findall(r'IFACE_\("([^"]*)"\)', block))
        python = {
            t.replace("{count}", "%s").replace("{date}", "%s")
            for t in (
                "{count} gift credit · expires {date}",
                "{count} gift credits · expire {date}",
                "{count} gift credit",
                "{count} gift credits",
            )
        }
        assert native == python | {NOTE}
        for count, stamp in ((4000, EXPIRY), (1, EXPIRY), (4000, None), (1, None)):
            label = state.format_gift_label(
                _snap(gift_credits_remaining=count, gift_credits_expire_at=stamp)
            )
            fmt = re.sub(r"[\d,]+", "%s", label, count=1).replace("Dec 28", "%s")
            assert fmt in native, label

    def test_lines_are_muted_and_gated_on_a_gift(self):
        card = self._card()
        block = self._gift_block(card)
        assert block.count("mark_last(layout, MixarCardElement::Muted);") == 2
        # Only drawn after the readiness gate, and only for a signed-in account.
        usage = card[card.index("void add_usage("):]
        assert usage.index("if (!info.usage_ready)") < usage.index("info.gift_remaining > 0")
        assert '"mixar_usage_gift_remaining"' in card
        assert '"mixar_usage_gift_expires"' in card

    def test_card_stays_inside_the_size_rule(self):
        assert len(self._card().splitlines()) <= 500
