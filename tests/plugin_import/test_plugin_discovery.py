# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for plugin_import's bpy-free discovery / enumeration / selection.

These three modules deliberately avoid importing ``bpy`` so they can be
exercised as ordinary Python against synthetic filesystem trees.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mixar.modules.plugin_import.core import discovery, source_select
from mixar.modules.plugin_import.core.enumerate import (
    list_addons,
    list_extensions,
    list_user_plugins,
)


# ---------------------------------------------------------------------------
# Fixture helpers — build a fake Blender user config tree.
# ---------------------------------------------------------------------------


def make_version(base, version):
    vdir = base / version
    vdir.mkdir(parents=True, exist_ok=True)
    return vdir


def add_addon_package(version_dir, name):
    pkg = version_dir / "scripts" / "addons" / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("# addon\n")
    return pkg


def add_addon_single_file(version_dir, name):
    addons = version_dir / "scripts" / "addons"
    addons.mkdir(parents=True, exist_ok=True)
    path = addons / f"{name}.py"
    path.write_text("# addon\n")
    return path


def add_extension(version_dir, repo, name, kind="add-on"):
    pkg = version_dir / "extensions" / repo / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "blender_manifest.toml").write_text(f'id = "{name}"\ntype = "{kind}"\n')
    return pkg


def fail_on(monkeypatch, operation, target):
    """Make one ``Path`` method raise ``OSError`` for one path only."""
    original = getattr(Path, operation)

    def fail_for_target(path, *args, **kwargs):
        if path == target:
            raise OSError("source unavailable")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, operation, fail_for_target)


# ---------------------------------------------------------------------------
# discovery
# ---------------------------------------------------------------------------


class TestBaseDirs:
    def test_macos_uses_application_support(self, tmp_path):
        bases = discovery.blender_base_dirs(platform="darwin", home=tmp_path, environ={})
        assert bases == [tmp_path / "Library" / "Application Support" / "Blender"]

    def test_windows_prefers_appdata(self, tmp_path):
        roaming = tmp_path / "Roaming"
        bases = discovery.blender_base_dirs(
            platform="win32", home=tmp_path, environ={"APPDATA": str(roaming)}
        )
        assert bases == [roaming / "Blender Foundation" / "Blender"]

    def test_windows_falls_back_when_appdata_missing(self, tmp_path):
        bases = discovery.blender_base_dirs(platform="win32", home=tmp_path, environ={})
        assert bases == [
            tmp_path / "AppData" / "Roaming" / "Blender Foundation" / "Blender"
        ]

    def test_linux_honours_xdg_config_home(self, tmp_path):
        xdg = tmp_path / "cfg"
        bases = discovery.blender_base_dirs(
            platform="linux", home=tmp_path, environ={"XDG_CONFIG_HOME": str(xdg)}
        )
        assert bases == [xdg / "blender"]

    def test_linux_defaults_to_dot_config(self, tmp_path):
        bases = discovery.blender_base_dirs(platform="linux", home=tmp_path, environ={})
        assert bases == [tmp_path / ".config" / "blender"]


class TestFindSourceVersions:
    def test_orders_newest_first(self, tmp_path):
        for v in ("4.2", "5.0", "4.10"):
            make_version(tmp_path, v)
        found = discovery.find_source_versions(bases=[tmp_path])
        # 4.10 must sort above 4.2 — numeric compare, not string compare.
        assert [v for v, _ in found] == ["5.0", "4.10", "4.2"]

    def test_ignores_non_version_dirs_and_files(self, tmp_path):
        make_version(tmp_path, "5.0")
        (tmp_path / "notaversion").mkdir()
        (tmp_path / "5.1").write_text("a file, not a dir")
        assert [v for v, _ in discovery.find_source_versions(bases=[tmp_path])] == ["5.0"]

    def test_missing_base_is_not_an_error(self, tmp_path):
        assert discovery.find_source_versions(bases=[tmp_path / "nope"]) == []

    def test_newest_source_version_returns_none_when_empty(self, tmp_path):
        assert discovery.newest_source_version(bases=[tmp_path]) is None


# ---------------------------------------------------------------------------
# enumerate
# ---------------------------------------------------------------------------


class TestListAddons:
    def test_finds_packages_and_single_files(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        add_addon_package(v, "my_addon")
        add_addon_single_file(v, "loose_addon")
        names = sorted(p.name for p in list_addons(v))
        assert names == ["loose_addon", "my_addon"]

    def test_skips_package_dir_without_init(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        (v / "scripts" / "addons" / "broken").mkdir(parents=True)
        assert list_addons(v) == []

    def test_skips_pycache_and_dotfiles(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        add_addon_package(v, "__pycache__")
        add_addon_package(v, ".hidden")
        add_addon_package(v, "real")
        assert [p.name for p in list_addons(v)] == ["real"]

    def test_missing_addons_dir_returns_empty(self, tmp_path):
        assert list_addons(make_version(tmp_path, "5.0")) == []


class TestListExtensions:
    def test_scans_every_repo_including_blender_org(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        add_extension(v, "blender_org", "node_wrangler")
        add_extension(v, "user_default", "blenderkit")
        found = {p.name: p.source_repo for p in list_extensions(v)}
        assert found == {"node_wrangler": "blender_org", "blenderkit": "user_default"}

    def test_requires_a_manifest(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        (v / "extensions" / "user_default" / "nomanifest").mkdir(parents=True)
        assert list_extensions(v) == []

    def test_xml_theme_is_not_an_importable_addon(self, tmp_path):
        v = make_version(tmp_path, "5.1")
        theme = add_extension(v, "blender_org", "forest", kind="theme")
        (theme / "forest.xml").write_text("<bpy><Theme/></bpy>")
        assert not source_select.has_importable_plugins(bases=[tmp_path])

        # A newer theme must not win deduplication over a real add-on.
        add_addon_package(make_version(tmp_path, "3.6"), "forest")
        [plugin] = source_select.scan_sources(bases=[tmp_path]).plugins
        assert (plugin.name, plugin.source_version, plugin.kind) == ("forest", "3.6", "addon")

    @pytest.mark.parametrize("data", [
        b'id = "unknown"\n',
        b'type = "add-on"\ninvalid = [',
        b'\xff',
        b'[metadata]\ntype = "add-on"',
    ])
    def test_bad_manifest_does_not_hide_valid_neighbors(self, tmp_path, data):
        v = make_version(tmp_path, "5.1")
        bad = add_extension(v, "user_default", "broken")
        (bad / "blender_manifest.toml").write_bytes(data)
        add_extension(v, "user_default", "good")
        assert [p.name for p in list_extensions(v)] == ["good"]

    def test_skips_repo_cache_dirs(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        add_extension(v, "user_default", ".blender_ext")
        add_extension(v, ".cache", "whatever")
        add_extension(v, "user_default", "real")
        assert [p.name for p in list_extensions(v)] == ["real"]


class TestListUserPlugins:
    def test_extensions_come_before_addons(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        add_addon_package(v, "an_addon")
        add_extension(v, "user_default", "an_extension")
        kinds = [p.kind for p in list_user_plugins(v)]
        assert kinds == ["extension", "addon"]

    def test_label_titlecases_underscored_names(self, tmp_path):
        v = make_version(tmp_path, "5.0")
        add_addon_package(v, "node_wrangler")
        assert list_user_plugins(v)[0].label == "Node Wrangler"


# ---------------------------------------------------------------------------
# source_select — every installed version, merged
# ---------------------------------------------------------------------------


def rows(scan):
    return [(p.source_version, p.name) for p in scan.plugins]


class TestScanSources:
    def test_every_version_is_listed_newest_first(self, tmp_path):
        """The regression: one plugin under the newest version used to hide
        everything an artist still had under 3.6 and 3.4."""
        add_extension(make_version(tmp_path, "5.3"), "user_default", "new_one")
        add_extension(make_version(tmp_path, "4.2"), "blender_org", "mid_one")
        add_addon_package(make_version(tmp_path, "3.6"), "old_one")
        loose = add_addon_single_file(make_version(tmp_path, "3.4"), "oldest_one")

        scan = source_select.scan_sources(bases=[tmp_path])

        assert rows(scan) == [("5.3", "new_one"), ("4.2", "mid_one"),
                              ("3.6", "old_one"), ("3.4", "oldest_one")]
        assert scan.plugin_versions == ["5.3", "4.2", "3.6", "3.4"]
        assert (scan.plugins[-1].path, scan.plugins[-1].is_dir) == (loose, False)

    def test_newest_copy_of_a_plugin_wins(self, tmp_path):
        newer = add_addon_package(make_version(tmp_path, "4.10"), "shared")
        add_addon_package(make_version(tmp_path, "4.2"), "shared")

        scan = source_select.scan_sources(bases=[tmp_path])
        assert [(p.source_version, p.path) for p in scan.plugins] == [("4.10", newer)]

    def test_names_differing_only_in_case_are_one_plugin(self, tmp_path):
        """They would land in the same folder on Windows and macOS."""
        add_addon_package(make_version(tmp_path, "4.2"), "HardOps")
        add_addon_package(make_version(tmp_path, "3.6"), "hardops")
        assert rows(source_select.scan_sources(bases=[tmp_path])) == [("4.2", "HardOps")]

    def test_an_extension_replaces_its_older_legacy_addon(self, tmp_path):
        add_extension(make_version(tmp_path, "4.2"), "blender_org", "looptools")
        add_addon_package(make_version(tmp_path, "3.6"), "looptools")
        [plugin] = source_select.scan_sources(bases=[tmp_path]).plugins
        assert (plugin.source_version, plugin.kind) == ("4.2", "extension")

    def test_an_empty_newer_version_hides_nothing(self, tmp_path):
        """Blender makes 5.1's config dir on first launch, leaving it empty
        while every plugin still lives under 5.0."""
        make_version(tmp_path, "5.1")
        add_extension(make_version(tmp_path, "5.0"), "user_default", "blenderkit")

        scan = source_select.scan_sources(bases=[tmp_path])
        assert rows(scan) == [("5.0", "blenderkit")]
        assert scan.versions == ["5.1", "5.0"]
        assert scan.plugin_versions == ["5.0"]

    @pytest.mark.parametrize("operation", ["iterdir", "is_dir", "is_file"])
    def test_scan_continues_after_addon_io_error(self, tmp_path, monkeypatch, operation):
        newer = make_version(tmp_path, "5.1")
        package = add_addon_package(newer, "broken")
        add_addon_single_file(newer, "readable")
        add_addon_package(make_version(tmp_path, "5.0"), "older")

        fail_on(monkeypatch, operation, {"iterdir": package.parent, "is_dir": package,
                                         "is_file": package / "__init__.py"}[operation])
        scan = source_select.scan_sources(bases=[tmp_path])
        readable = [] if operation == "iterdir" else [("5.1", "readable")]
        assert rows(scan) == [*readable, ("5.0", "older")]

    @pytest.mark.parametrize("operation, target", [
        ("is_dir", "5.1"),
        ("iterdir", "5.1/extensions"),
        ("iterdir", "5.1/extensions/user_default"),
        ("is_file", "5.1/extensions/user_default/broken/blender_manifest.toml"),
        ("open", "5.1/extensions/user_default/broken/blender_manifest.toml"),
    ])
    def test_an_unreadable_version_does_not_hide_the_others(
        self, tmp_path, monkeypatch, operation, target
    ):
        add_extension(make_version(tmp_path, "5.1"), "user_default", "broken")
        add_addon_package(make_version(tmp_path, "3.6"), "older")
        fail_on(monkeypatch, operation, tmp_path / target)
        assert rows(source_select.scan_sources(bases=[tmp_path])) == [("3.6", "older")]

    def test_loose_addon_removed_after_listing(self, tmp_path, monkeypatch):
        version = make_version(tmp_path, "5.1")
        removed = add_addon_single_file(version, "removed")
        add_addon_single_file(version, "readable")
        iterdir = Path.iterdir

        def list_then_remove(path):
            entries = list(iterdir(path))
            if path == removed.parent:
                removed.unlink()
            return entries

        monkeypatch.setattr(Path, "iterdir", list_then_remove)
        assert rows(source_select.scan_sources(bases=[tmp_path])) == [("5.1", "readable")]

    def test_none_when_no_blender_installed(self, tmp_path):
        assert source_select.scan_sources(bases=[tmp_path]) is None

    def test_installed_but_empty_is_distinguishable_from_absent(self, tmp_path):
        """'No Blender found' and 'Blender found, nothing to import' must
        read differently."""
        make_version(tmp_path, "5.0")
        make_version(tmp_path, "3.6")

        scan = source_select.scan_sources(bases=[tmp_path])

        assert scan is not None            # Blender IS installed...
        assert not scan.has_plugins        # ...but has nothing to offer.
        assert (scan.versions, scan.path) == (["5.0", "3.6"], tmp_path)

    @pytest.mark.parametrize("populated", [True, False])
    def test_has_importable_plugins_tracks_plugin_presence(self, tmp_path, populated):
        v = make_version(tmp_path, "5.0")
        if populated:
            add_addon_package(v, "something")
        assert source_select.has_importable_plugins(bases=[tmp_path]) is populated
