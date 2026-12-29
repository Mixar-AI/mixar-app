# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One settings import from start to report, and what the agent sees of it."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from mixar.modules.plugin_import.core import (
    agent_api,
    discovery,
    importer,
    prefs_worker,
    report,
    settings_apply,
    settings_job,
    source_select,
)
from mixar.modules.plugin_import.core.enumerate import PluginInfo


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """Blender 5.3 and 3.6 with preferences and an add-on each; nothing real
    is read, enabled or saved."""
    old = tmp_path / "3.6" / "tool.py"
    old.parent.mkdir()
    old.write_text("x = 1")
    new = tmp_path / "5.3" / "gizmo.py"
    new.parent.mkdir()
    new.write_text("x = 1")
    plugins = [PluginInfo("gizmo", "addon", new, False, source_version="5.3"),
               PluginInfo("tool", "addon", old, False, source_version="3.6")]
    calls = MagicMock()
    calls.read.return_value = {
        "keymaps": {"preset": "Blender", "options": {}, "keymaps": []},
        "theme": {"values": {}, "partial": True}}
    calls.enable.return_value = (True, "")
    calls.keymaps.return_value = {"applied": 2, "already": 0, "skipped": 1, "options": 1,
                                  "preset": "Blender", "custom": True}
    calls.theme.return_value = {"values": 9, "partial": True}
    versions = [("5.3", tmp_path / "5.3"), ("3.6", tmp_path / "3.6")]
    monkeypatch.setattr(settings_job, "bpy", MagicMock())
    monkeypatch.setattr(report, "bpy", MagicMock())
    monkeypatch.setattr(settings_job, "scan_sources", lambda: source_select.SourceScan(
        ["5.3", "3.6"], tmp_path, plugins))
    for module in (settings_job, discovery):
        monkeypatch.setattr(module, "find_preference_versions", lambda: versions)
    monkeypatch.setattr(settings_job, "read_preferences", calls.read)
    monkeypatch.setattr(importer, "resolve_targets", lambda: importer.Targets(
        tmp_path / "addons", "user_default", tmp_path / "ext"))
    monkeypatch.setattr(importer, "_refresh", lambda any_extension: None)
    monkeypatch.setattr(importer, "_enable", calls.enable)
    monkeypatch.setattr(importer, "save_userpref", calls.save)
    monkeypatch.setattr(settings_apply, "apply_keymaps", calls.keymaps)
    monkeypatch.setattr(settings_apply, "apply_theme", calls.theme)
    calls.addons_dir = tmp_path / "addons"
    yield calls
    settings_job._active = settings_job._steps = None
    settings_job._runs.clear()


def run(**choice):
    finished = []
    job = settings_job.SettingsImport(**choice)
    assert settings_job.start(job, finished.append) == ""
    settings_job._active[1].join(10)
    while settings_job.tick() is not None:
        pass
    assert finished == [job] and job.done and not settings_job.is_running()
    return job


class TestRun:
    def test_everything_in_one_go(self, machine):
        job = run(addons=True, keymaps=True, theme=True)
        assert set(job.result) == {"addons", "keymaps", "theme"}
        assert job.result["addons"]["enabled"] == 2
        assert (machine.addons_dir / "tool.py").exists()
        assert machine.read.call_args.args[0].name == "5.3"    # newest by default
        # Add-ons first, so their operators exist when shortcuts are added.
        order = [name for name, _args, _kw in machine.mock_calls]
        assert order == ["read", "enable", "enable", "keymaps", "theme", "save"]

    def test_only_what_was_ticked(self, machine):
        job = run(theme=True, version="3.6")
        assert set(job.result) == {"theme"}
        assert machine.read.call_args.args[0].name == "3.6"
        assert machine.read.call_args.kwargs["keymaps"] is False
        machine.enable.assert_not_called()

    def test_the_checklist_decides(self, machine):
        job = run(addons=True, selection={"tool": False, "vanished": True})
        assert not (machine.addons_dir / "gizmo.py").exists()
        machine.enable.assert_not_called()
        assert job.result["addons"]["status"] == {"tool": "skipped", "vanished": "failed"}
        assert job.result["addons"]["problems"] == [
            {"name": "vanished", "reason": settings_job.GONE}]

    def test_unreadable_preferences_do_not_cost_the_addons(self, machine):
        machine.read.side_effect = prefs_worker.PreferencesUnreadable("1")
        job = run(addons=True, keymaps=True)
        assert job.result["addons"]["enabled"] == 2
        assert job.result["keymaps"]["error"] == settings_job.UNREADABLE

    def test_no_settings_applied_or_saved_after_failed_load(self, machine):
        machine.read.side_effect = prefs_worker.PreferencesUnreadable("factory fallback")
        job = run(keymaps=True, theme=True)
        assert job.result == {part: {"version": "5.3", "error": settings_job.UNREADABLE}
                              for part in ("keymaps", "theme")}
        machine.theme.assert_not_called()
        machine.keymaps.assert_not_called()
        machine.save.assert_not_called()

    def test_a_failing_part_does_not_cost_the_next(self, machine):
        machine.keymaps.side_effect = RuntimeError("boom")
        job = run(keymaps=True, theme=True)
        assert job.result["keymaps"]["error"] == settings_job.UNREADABLE
        assert job.result["theme"]["values"] == 9

    def test_no_saved_preferences(self, machine, monkeypatch):
        monkeypatch.setattr(settings_job, "find_preference_versions", lambda: [])
        assert run(theme=True).result == {"theme": {"error": settings_job.NO_PREFERENCES}}
        machine.save.assert_not_called()

    def test_one_at_a_time_and_something_must_be_chosen(self, machine):
        assert settings_job.start(settings_job.SettingsImport(), None) == (
            settings_job.NOTHING_CHOSEN)
        assert settings_job.start(settings_job.SettingsImport(theme=True), None) == ""
        assert settings_job.start(settings_job.SettingsImport(theme=True), None) == (
            settings_job.BUSY)


class TestAgent:
    def finish(self):
        settings_job._active[1].join(10)
        while settings_job.tick() is not None:
            pass

    def test_start_then_status(self, machine):
        started = agent_api.start_import({"addons": True, "keymaps": True, "version": "3.6"})
        assert started["status"] == "started"
        assert agent_api.import_status(started["import_id"]) == {"status": "running"}
        self.finish()
        done = agent_api.import_status(started["import_id"])
        assert done["status"] == "done"
        assert done["keymaps"]["version"] == "3.6"
        assert "theme" not in done
        assert "/" not in json.dumps(done)    # no local path leaves the app

    def test_failed_plugins_keep_local_paths_out_of_agent_results(self, machine, monkeypatch):
        def copy(src, *args):
            if src.name == "tool.py":
                raise PermissionError("/private/alice/addons/tool.py")
            return importer.STATUS_IMPORTED

        monkeypatch.setattr(importer, "_copy_in", copy)
        machine.enable.return_value = (False, r"ImportError: C:\Users\Alice\gizmo.py")
        job = run(addons=True, keymaps=True, theme=True)
        assert job.result["keymaps"]["applied"] == 2
        assert job.result["theme"]["values"] == 9
        done = agent_api.import_status(job.id)
        assert done["addons"]["problems"] == [
            {"name": "gizmo", "reason": "Could not enable add-on"},
            {"name": "tool", "reason": "Could not copy add-on"}]
        # The Preferences panel keeps the full diagnostic.
        assert "gizmo.py" in job.result["addons"]["problems"][0]["reason"]

    @pytest.mark.parametrize("params, words", [
        ({}, "Choose"), (None, "Choose"), ({"addons": "yes"}, "Choose"),
        ({"theme": True, "version": "../../evil"}, "no saved preferences"),
    ])
    def test_refusals(self, machine, params, words):
        answer = agent_api.start_import(params)
        assert (answer["import_id"], answer["status"]) == (None, "failed")
        assert words in answer["error"]

    def test_unknown_id(self):
        assert agent_api.import_status("settings-999")["status"] == "failed"


def test_the_report_names_each_part():
    lines, trouble = report.summary_lines({
        "addons": {"imported": 2, "already_present": 0, "enabled": 1,
                   "problems": [{"name": "old", "reason": "No module named 'bgl'"}]},
        "keymaps": {"version": "3.6", "applied": 7, "options": 2, "skipped": 1, "custom": True},
        "theme": {"error": settings_job.UNREADABLE}})
    assert trouble
    assert lines == [
        "Add-ons: 2 imported, 0 already in Mixar, 1 enabled",
        "Add-ons that did not work: 1",
        "old: No module named 'bgl'",
        "Keymaps: 9 changes imported from Blender 3.6",
        "Shortcuts with no match in Mixar: 1",
        "Theme: The old preferences could not be read"]
