# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import/enable contracts for ``plugin_import.core.importer``.

``bpy`` and ``addon_utils`` are MagicMocks under this suite, so these
pin the call contract — what the importer asks Blender to do, and in
what order — rather than real file copies. Both contracts here are
platform-neutral and matter equally on Windows, where the destination
is ``%APPDATA%/Mixar/5.0/scripts/addons``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.plugin_import.constants import (
    ENABLE_FAILED,
    KIND_ADDON,
    KIND_EXTENSION,
    STATUS_FAILED,
    STATUS_IMPORTED,
)
from mixar.modules.plugin_import.core import importer as imp
from mixar.modules.plugin_import.core.enumerate import PluginInfo


def _call_names(mock: MagicMock) -> list[str]:
    """Flattened attribute path of every call made on ``mock``."""
    return [name for name, _args, _kwargs in mock.mock_calls if name]


class TestRefreshPutsAddonsOnSysPath:
    """The High-severity first-run bug.

    The copy worker may have *just created* the user
    addons dir, which means it was absent at startup and so never made it
    onto ``sys.path``. ``preferences.addon_refresh`` only rebuilds the
    bl_info cache — ``bpy.utils.refresh_script_paths()`` is the only call
    that fixes the path, and without it every legacy add-on copies in and
    then fails to enable with ModuleNotFoundError.
    """

    def test_refresh_script_paths_is_called(self, monkeypatch):
        bpy = MagicMock()
        monkeypatch.setattr(imp, "bpy", bpy)
        imp._refresh(any_extension=False)
        bpy.utils.refresh_script_paths.assert_called_once_with()

    def test_it_runs_before_the_metadata_rescan(self, monkeypatch):
        bpy = MagicMock()
        monkeypatch.setattr(imp, "bpy", bpy)
        imp._refresh(any_extension=False)
        names = _call_names(bpy)
        assert names.index("utils.refresh_script_paths") < names.index(
            "ops.preferences.addon_refresh"
        )

    def test_a_failing_refresh_never_aborts_the_batch(self, monkeypatch):
        bpy = MagicMock()
        bpy.utils.refresh_script_paths.side_effect = RuntimeError("boom")
        monkeypatch.setattr(imp, "bpy", bpy)
        imp._refresh(any_extension=False)          # must not raise
        bpy.ops.preferences.addon_refresh.assert_called_once()

    def test_the_path_is_refreshed_before_anything_is_enabled(
        self, monkeypatch, tmp_path
    ):
        """End-to-end ordering through import_all, not just _refresh."""
        order: list[str] = []
        monkeypatch.setattr(imp, "mixar_addons_dir", lambda: tmp_path / "addons")
        monkeypatch.setattr(
            imp, "target_extension_repo", lambda: ("user_default", tmp_path / "ext")
        )
        monkeypatch.setattr(
            imp, "_copy_in", lambda src, dst, is_dir: imp.STATUS_IMPORTED
        )
        monkeypatch.setattr(
            imp, "_refresh", lambda any_extension: order.append("refresh")
        )
        monkeypatch.setattr(
            imp, "_enable", lambda module_id: (order.append("enable"), (True, ""))[1]
        )
        monkeypatch.setattr(imp, "save_userpref", lambda: None)

        plugin = PluginInfo(
            name="demo", kind=KIND_ADDON, path=tmp_path / "demo", is_dir=True
        )
        imp.import_all([plugin], {"demo": True})
        assert order == ["refresh", "enable"]


class TestEnableReportsTheRealReason:
    """``addon_utils.enable`` swallows the exception and returns None, so
    the reason has to be captured through ``handle_error`` or every
    failure reaches the user as the misleading "not found"."""

    def test_the_captured_exception_becomes_the_message(self, monkeypatch):
        def fake_enable(module_id, *, handle_error=None, **kwargs):
            handle_error(RuntimeError("needs Blender 9.9"))
            return None

        monkeypatch.setattr(imp, "addon_utils", SimpleNamespace(enable=fake_enable))
        ok, err = imp._enable("some_addon")
        assert ok is False
        assert err == "RuntimeError: needs Blender 9.9"

    def test_a_handler_is_always_passed(self, monkeypatch):
        enable = MagicMock(return_value=MagicMock())
        monkeypatch.setattr(imp, "addon_utils", SimpleNamespace(enable=enable))
        imp._enable("some_addon")
        assert callable(enable.call_args.kwargs["handle_error"])

    def test_silent_none_still_falls_back(self, monkeypatch):
        """No exception raised, module still missing — keep the old text."""
        enable = MagicMock(return_value=None)
        monkeypatch.setattr(imp, "addon_utils", SimpleNamespace(enable=enable))
        ok, err = imp._enable("some_addon")
        assert (ok, err) == (False, "add-on not found after import")

    def test_success_reports_no_error(self, monkeypatch):
        monkeypatch.setattr(imp, "addon_utils", SimpleNamespace(enable=MagicMock()))
        assert imp._enable("some_addon") == (True, "")

    def test_the_reason_reaches_the_checklist_row(self, monkeypatch, tmp_path):
        monkeypatch.setattr(imp, "mixar_addons_dir", lambda: tmp_path / "addons")
        monkeypatch.setattr(
            imp, "target_extension_repo", lambda: ("user_default", tmp_path / "ext")
        )
        monkeypatch.setattr(
            imp, "_copy_in", lambda src, dst, is_dir: imp.STATUS_IMPORTED
        )
        monkeypatch.setattr(imp, "_refresh", lambda any_extension: None)
        monkeypatch.setattr(imp, "save_userpref", lambda: None)
        monkeypatch.setattr(
            imp, "_enable", lambda module_id: (False, "RuntimeError: nope")
        )

        plugin = PluginInfo(
            name="demo", kind=KIND_ADDON, path=tmp_path / "demo", is_dir=True
        )
        summary = imp.import_all([plugin], {"demo": True})
        assert summary.items[0].enable_status == ENABLE_FAILED
        assert summary.items[0].message == "RuntimeError: nope"


class TestUnresolvableDestinationFailsLoudly:
    """``user_resource`` returns "" when it cannot resolve the directory, and
    ``Path("")`` is ``Path(".")`` — unguarded, the whole import lands in the
    process CWD while reporting success. Most likely on Windows (redirected
    ``%APPDATA%``, OneDrive profiles, locked-down machines)."""

    def test_empty_resource_path_is_refused(self, monkeypatch):
        bpy = MagicMock()
        bpy.utils.user_resource.return_value = ""
        monkeypatch.setattr(imp, "bpy", bpy)
        with pytest.raises(imp.PluginImportUnavailable):
            imp.mixar_addons_dir()

    def test_nothing_is_copied_and_every_row_says_why(self, monkeypatch, tmp_path):
        monkeypatch.setattr(imp, "target_extension_repo", lambda: ("user_default", tmp_path))
        monkeypatch.setattr(
            imp,
            "mixar_addons_dir",
            MagicMock(side_effect=imp.PluginImportUnavailable("no profile dir")),
        )
        copied = MagicMock()
        monkeypatch.setattr(imp, "_copy_in", copied)

        plugin = PluginInfo(
            name="demo", kind=KIND_ADDON, path=tmp_path / "demo", is_dir=True
        )
        summary = imp.import_all([plugin], {"demo": True})

        copied.assert_not_called()
        assert summary.imported == 0
        assert summary.failed == 1
        assert summary.items[0].message == "no profile dir"

    def test_a_real_path_still_passes_through(self, monkeypatch):
        bpy = MagicMock()
        bpy.utils.user_resource.return_value = r"C:\Users\raj\AppData\Roaming\Mixar"
        monkeypatch.setattr(imp, "bpy", bpy)
        assert str(imp.mixar_addons_dir()).endswith("Mixar")

    def test_paths_are_only_created_by_the_copy_worker(self, monkeypatch, tmp_path):
        def user_resource(resource, *, path, create=False):
            assert not create
            return str(tmp_path / path)

        bpy = MagicMock()
        bpy.context.preferences.extensions.repos = []
        bpy.utils.user_resource.side_effect = user_resource
        monkeypatch.setattr(imp, "bpy", bpy)
        targets = imp.resolve_targets()
        assert targets.addons_dir == tmp_path / "addons"
        assert targets.repo_dir == tmp_path / "user_default"
        assert not list(tmp_path.iterdir())

    def test_blocked_repo_does_not_stop_legacy_addons(self, monkeypatch, tmp_path):
        repo = tmp_path / "user_default"
        repo.write_text("occupied")
        bpy = MagicMock()
        bpy.context.preferences.extensions.repos = [
            SimpleNamespace(module="user_default", directory=str(repo))]
        bpy.utils.user_resource.return_value = str(tmp_path / "addons")
        monkeypatch.setattr(imp, "bpy", bpy)
        legacy = tmp_path / "legacy.py"
        legacy.write_text("x = 1")
        package = tmp_path / "package"
        package.mkdir()
        (package / "__init__.py").touch()
        summary, ids = imp.copy_all([
            PluginInfo("package", KIND_EXTENSION, package, True),
            PluginInfo("legacy", KIND_ADDON, legacy, False),
        ], imp.resolve_targets())
        assert [item.import_status for item in summary.items] == [STATUS_FAILED, STATUS_IMPORTED]
        assert summary.items[0].message
        assert ids == {"legacy": "legacy"}
        assert repo.read_text() == "occupied"
        assert (tmp_path / "addons/legacy.py").read_text() == "x = 1"

    @pytest.mark.parametrize("blocked, error", [
        ("mixar_addons_dir", PermissionError("denied")),
        ("target_extension_repo", RuntimeError("unavailable")),
    ])
    def test_lookup_failure_affects_only_its_own_kind(self, blocked, error, monkeypatch, tmp_path):
        monkeypatch.setattr(imp, "mixar_addons_dir", lambda: tmp_path / "addons")
        monkeypatch.setattr(
            imp, "target_extension_repo", lambda: ("user_default", tmp_path / "ext")
        )
        monkeypatch.setattr(imp, blocked, MagicMock(side_effect=error))
        copy = MagicMock(return_value=STATUS_IMPORTED)
        monkeypatch.setattr(imp, "_copy_in", copy)
        summary, ids = imp.copy_all([
            PluginInfo("tool", KIND_ADDON, tmp_path / "tool.py", False),
            PluginInfo("package", KIND_EXTENSION, tmp_path / "package", True),
        ], imp.resolve_targets())
        assert (summary.imported, summary.failed) == (1, 1)
        assert [item.message for item in summary.items if item.import_status == STATUS_FAILED] == [
            str(error)]
        assert ids == ({"package": "bl_ext.user_default.package"} if blocked == "mixar_addons_dir"
                       else {"tool": "tool"})
        copy.assert_called_once()


class TestImportFromSeveralVersions:
    def test_each_plugin_is_copied_from_its_own_version(self, monkeypatch, tmp_path):
        """One batch mixes versions, and a source that vanished after the scan
        fails alone."""
        package = tmp_path / "5.3" / "newer"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("FROM = '5.3'")
        loose = tmp_path / "3.6" / "older.py"
        loose.parent.mkdir()
        loose.write_text("FROM = '3.6'")
        addons = tmp_path / "addons"
        monkeypatch.setattr(imp, "mixar_addons_dir", lambda: addons)
        monkeypatch.setattr(
            imp, "target_extension_repo", lambda: ("user_default", tmp_path / "ext")
        )
        monkeypatch.setattr(imp, "_refresh", lambda any_extension: None)

        summary = imp.import_all([
            PluginInfo("newer", KIND_ADDON, package, is_dir=True, source_version="5.3"),
            PluginInfo("gone", KIND_ADDON, tmp_path / "3.4" / "gone", is_dir=True,
                       source_version="3.4"),
            PluginInfo("older", KIND_ADDON, loose, is_dir=False, source_version="3.6"),
        ], {})

        assert (summary.imported, summary.failed) == (2, 1)
        assert (addons / "newer" / "__init__.py").read_text() == "FROM = '5.3'"
        assert (addons / "older.py").read_text() == "FROM = '3.6'"
        assert not (addons / "gone").exists()
