# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The import offer on the first-launch splash, and how it hands over."""

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.common.utils import tour as tour_state
from mixar.modules.onboarding import core as onboarding
from mixar.modules.onboarding.core import persistence
from mixar.modules.plugin_import.core import first_run, report, settings_job, version_choice
from mixar.modules.plugin_import.core.enumerate import PluginInfo
from mixar.modules.plugin_import.core.source_select import SourceScan
from mixar.modules.plugin_import.ui import first_run_drawer

SPLASH = Path(__file__).resolve().parents[2] / "src/scripts/mixar/bootstrap/splash_quick_setup.py"


@pytest.fixture
def machine(monkeypatch):
    """Set what is installed: versions, the version of each add-on, and the
    versions with preferences."""
    monkeypatch.setattr(first_run, "_offer", None)
    monkeypatch.setattr(first_run, "_thread", None)
    monkeypatch.setattr(version_choice, "_items", [(version_choice.NONE, "-", "")])
    monkeypatch.setattr(version_choice, "_started", False)

    def install(versions, addons=(), preferences=()):
        plugins = [PluginInfo(f"tool{i}", "addon", Path("x"), False, source_version=version)
                   for i, version in enumerate(addons)]
        monkeypatch.setattr(first_run, "scan_sources", lambda: SourceScan(
            list(versions), Path("x"), plugins) if versions else None)
        monkeypatch.setattr(version_choice, "find_preference_versions",
                            lambda: [(version, Path("x")) for version in preferences])
    return install


def ticks(**state):
    return SimpleNamespace(**{"import_addons": True, "import_keymaps": True,
                              "import_theme": False, "running": False, **state})


class TestOffer:
    def test_counts_every_version_that_has_something(self, machine):
        machine(["5.3", "5.1", "3.6", "3.4"], addons=["5.3", "3.4"], preferences=["3.6"])
        assert first_run.offer() == first_run.Offer(("5.3", "3.6", "3.4"), 2, ("3.6",))
        assert version_choice.available() == ["3.6"]

    @pytest.mark.parametrize("versions", [[], ["5.3"]])
    def test_nothing_to_bring_is_no_offer(self, machine, versions):
        machine(versions)
        assert first_run.offer() is None

    def test_a_slow_disk_does_not_hold_the_splash(self, machine, monkeypatch):
        machine(["3.6"], addons=["3.6"])
        scan = first_run.scan_sources
        monkeypatch.setattr(first_run, "scan_sources", lambda: (time.sleep(0.5), scan())[1])
        started = time.monotonic()
        assert first_run.offer() is None
        assert time.monotonic() - started < 0.4
        first_run._thread.join(5)
        assert first_run.offer().addons == 1

    def test_an_unreadable_disk_is_no_offer(self, machine, monkeypatch):
        monkeypatch.setattr(first_run, "scan_sources", MagicMock(side_effect=OSError))
        assert first_run.offer() is None

    def test_a_tick_for_something_that_is_not_there_is_ignored(self, machine):
        machine(["3.6"], addons=["3.6"])
        first_run.offer()
        assert first_run.chosen_parts(ticks(import_theme=True)) == {
            "addons": True, "keymaps": False, "theme": False}


class TestSplash:
    def context(self, state):
        return SimpleNamespace(window_manager=SimpleNamespace(mixie_plugin_import=state))

    def test_draws_nothing_without_an_offer(self, machine):
        machine([])
        layout = MagicMock()
        assert first_run_drawer.draw_first_run(layout, self.context(ticks())) is False
        assert layout.mock_calls == []

    def test_draws_nothing_before_the_state_exists(self, machine):
        machine(["3.6"], addons=["3.6"])
        assert first_run_drawer.draw_first_run(MagicMock(), self.context(None)) is False

    def test_offers_a_way_past_it(self):
        source = SPLASH.read_text(encoding="utf-8")
        assert 'text="Continue Without Importing"' in source
        assert 'text="Continue")' in source


class TestHandOver:
    """The result must not end up behind the splash or the tour's video, and
    the tour must not start in the middle of the import."""

    @pytest.fixture
    def toast(self, monkeypatch):
        bpy = MagicMock()
        bpy.context.window_manager.mixar_splash_open = False
        pushed = []
        monkeypatch.setattr(report, "bpy", bpy)
        monkeypatch.setattr(report, "_push_toast", lambda lines, _trouble: pushed.append(lines))
        return bpy, pushed

    @pytest.mark.parametrize("cover", ["splash", "tour"])
    def test_the_result_waits_until_it_can_be_read(self, toast, monkeypatch, cover):
        bpy, pushed = toast
        bpy.context.window_manager.mixar_splash_open = cover == "splash"
        monkeypatch.setattr(onboarding, "_scheduled", cover == "tour")
        report.publish(SimpleNamespace(result={}))
        show = bpy.app.timers.register.call_args.args[0]
        assert show() == report._HOLD_POLL_S and pushed == []
        bpy.context.window_manager.mixar_splash_open = False
        monkeypatch.setattr(onboarding, "_scheduled", False)
        assert show() is None and pushed == [[]]

    def test_otherwise_it_shows_at_once(self, toast, monkeypatch):
        monkeypatch.setattr(onboarding, "_scheduled", False)
        report.publish(SimpleNamespace(result={}))
        assert toast[1] == [[]]
        toast[0].app.timers.register.assert_not_called()

    def test_the_tour_waits_for_the_import_but_not_forever(self, monkeypatch, tmp_path):
        import importlib

        monkeypatch.setattr(persistence, "_seen_path", lambda: str(tmp_path / "seen.json"))
        monkeypatch.setattr(onboarding, "_scheduled", False)
        monkeypatch.setattr(onboarding, "_operator_registered", lambda _op: True)
        timers, invoked = [], []
        monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace(
            app=SimpleNamespace(timers=SimpleNamespace(
                register=lambda fn, **_kw: timers.append(fn))),
            ops=SimpleNamespace(mixar=SimpleNamespace(
                onboarding_tour=lambda *_a, **_kw: invoked.append(1)))))
        splash = SimpleNamespace(onboarding_can_start=lambda: True)
        monkeypatch.setitem(sys.modules, "mixar.bootstrap.splash_menu", splash)
        monkeypatch.setattr(importlib.import_module("mixar.bootstrap"), "splash_menu",
                            splash, raising=False)
        monkeypatch.setattr(importlib.import_module("mixar.modules.onboarding.core.tour"),
                            "is_available", lambda: True)
        monkeypatch.setattr(settings_job, "is_running", lambda: True)
        now = [100.0]
        monkeypatch.setattr(onboarding, "time", SimpleNamespace(monotonic=lambda: now[0]))

        assert onboarding.maybe_show_tour("ada@example.com")
        assert timers[0]() == 0.3 and invoked == [] and tour_state.tour_pending()
        now[0] += onboarding._IMPORT_WAIT_S
        assert timers[0]() is None and invoked == [1] and not tour_state.tour_pending()
