# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The viewport lock is on by default, and the Preferences toggle gates it."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

from mixar.modules.agent_viewport_lock.core import preferences, state_probe


class BusyScene:
    mixie_session_id = ""
    mixie_chat_state = "BUSY"
    mixie_chat_active_turn_mode = "AGENT"


def test_on_by_default(monkeypatch):
    monkeypatch.setattr(preferences, "get_config", lambda: {})
    assert preferences.is_enabled() is True


def test_saved_off_choice_is_read_back(monkeypatch):
    stored = {}
    monkeypatch.setattr(preferences, "get_config", lambda: stored)
    monkeypatch.setattr(preferences, "add_config",
                        lambda key, value: stored.update({key: value}) or True)
    preferences.set_enabled(False)
    assert stored == {"agent_viewport_lock": False}
    assert preferences.is_enabled() is False


def test_toggle_gates_the_running_turn(monkeypatch):
    stored = {"agent_viewport_lock": False}
    monkeypatch.setattr(preferences, "get_config", lambda: stored)
    assert state_probe.is_agent_executing(BusyScene()) is False
    stored["agent_viewport_lock"] = True
    assert state_probe.is_agent_executing(BusyScene()) is True


def test_property_setter_saves_and_returns_none(monkeypatch):
    from mixar.bootstrap import agent_viewport_lock_module as boot
    saved = []
    monkeypatch.setattr(preferences, "set_enabled",
                        lambda value: saved.append(value) or True)
    assert boot._set_lock_preference(None, False) is None
    assert saved == [False]
