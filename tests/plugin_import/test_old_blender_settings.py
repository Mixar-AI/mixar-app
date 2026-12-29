# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reading an old Blender's preferences, and moving them as plain data.

``userpref_blender_3_0.blend.xz`` was saved by Blender 3.0.1. The whole import
runs in real Blender in
``tests/qa/previous_blender_settings_blender_smoke.py``; these pin the parts
that need no Blender.
"""

from __future__ import annotations

import lzma
from pathlib import Path
from types import SimpleNamespace

import pytest

from mixar.modules.plugin_import.constants import MIXAR_PREFERENCES_FILE, PREFERENCES_FILE
from mixar.modules.plugin_import.core import (
    discovery,
    keymap_data,
    old_preferences,
    prefs_worker,
    theme_data,
)

REPO = Path(__file__).resolve().parents[2]

FIXTURE = Path(__file__).with_name("userpref_blender_3_0.blend.xz")


@pytest.fixture(scope="module")
def saved_by_3_0():
    return lzma.decompress(FIXTURE.read_bytes())


def make_preferences(base, version, data=b"prefs"):
    path = base / version / PREFERENCES_FILE
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    return base / version


class TestPreferenceVersions:
    def test_only_versions_with_saved_preferences_newest_first(self, tmp_path):
        make_preferences(tmp_path, "3.6")
        make_preferences(tmp_path, "4.10")
        (tmp_path / "5.1" / "config").mkdir(parents=True)    # opened, nothing changed
        found = discovery.find_preference_versions(bases=[tmp_path])
        assert [version for version, _path in found] == ["4.10", "3.6"]


class TestOldPreferences:
    def test_only_the_version_changes(self, saved_by_3_0):
        """Blender resets a theme saved before 5.0, going by these two fields."""
        patched = old_preferences.OldPreferences(saved_by_3_0).as_compatible()
        assert patched[:12] == b"BLENDER-v500"
        assert len(patched) == len(saved_by_3_0)
        changed = [i for i, (a, b) in enumerate(zip(saved_by_3_0, patched)) if a != b]
        assert len(changed) <= 5    # 3 header digits, one 16-bit number

    def test_reads_the_theme_fields_of_that_version(self, saved_by_3_0):
        names = old_preferences.OldPreferences(saved_by_3_0).theme_field_names()
        assert {"inner", "outline", "wire", "shaded", "show_back_grad"} <= names
        assert "grid_axis_brightness" not in names    # added later

    @pytest.mark.parametrize("header", [b"BLENDER-v510", b"BLENDER17-01v0500"])
    def test_blender_reads_5_x_itself(self, header):
        assert old_preferences.parse_old_preferences(header + b"\0" * 64) is None

    @pytest.mark.parametrize("cut", [40, 5000])
    def test_a_damaged_file_is_an_error_not_a_guess(self, saved_by_3_0, cut):
        with pytest.raises(ValueError):
            old_preferences.OldPreferences(saved_by_3_0[:cut])


class TestDropMissing:
    def test_a_field_the_old_theme_lacked_is_left_out(self):
        data = {"wire": [0, 0, 0], "new_color": [0, 0, 0], "renamed": [0.5, 0.5, 0.5]}
        assert theme_data.drop_missing(data, frozenset({"wire"})) == {
            "wire": [0, 0, 0],                 # really black
            "renamed": [0.5, 0.5, 0.5],        # stored under another name
        }

    def test_a_group_that_did_not_exist_is_left_out_whole(self):
        data = {"wcol_new": {"inner": [0, 0, 0, 0], "text": [0, 0, 0]},
                "wcol_old": {"inner": [1, 0, 0, 1], "text": [0, 0, 0]}}
        assert theme_data.drop_missing(data, frozenset({"inner", "text"})) == {
            "wcol_old": data["wcol_old"]}

    def test_fields_stored_under_another_name(self):
        data = {"show_shaded": False, "background_type": "LINEAR"}
        names = frozenset({"shaded", "show_back_grad"})
        assert theme_data.drop_missing(data, names) == data
        assert theme_data.drop_missing(data, frozenset()) == {}


# ---------------------------------------------------------------------------
# Theme and keymap data against small stand-ins for Blender's types
# ---------------------------------------------------------------------------


def prop(identifier, kind="FLOAT", struct=None, is_array=False):
    return SimpleNamespace(identifier=identifier, type=kind, is_readonly=False, is_array=is_array,
                           fixed_type=SimpleNamespace(identifier=struct) if struct else None)


def rna(props, **values):
    return SimpleNamespace(bl_rna=SimpleNamespace(properties=props), **values)


class TestTheme:
    def make(self, value):
        space = rna([prop("back", is_array=True)], back=[value] * 3)
        ui = rna([prop("alpha"), prop("mixar_brand")], alpha=value, mixar_brand=value)
        outside = rna([prop("secret")], secret=value)
        return rna(
            [prop("user_interface", "POINTER", "ThemeUserInterface"),
             prop("mixie", "POINTER", "ThemeMixie"), prop("name", "STRING"),
             prop("owner", "POINTER", "Preferences")],
            user_interface=ui, mixie=space, name="x", owner=outside)

    def test_mixar_colors_never_travel(self):
        assert theme_data.theme_to_data(self.make(0.5)) == {"user_interface": {"alpha": 0.5}}

    def test_data_cannot_reach_past_the_theme(self):
        theme = self.make(0.1)
        count = theme_data.apply_theme(theme, {
            "user_interface": {"alpha": 0.9, "mixar_brand": 0.9, "gone": 1},
            "mixie": {"back": [1, 1, 1]}, "owner": {"secret": 1}, "name": "y"})
        assert count == 1
        assert theme.user_interface.alpha == 0.9
        assert theme.user_interface.mixar_brand == 0.1
        assert (theme.mixie.back, theme.owner.secret, theme.name) == ([0.1] * 3, 0.1, "x")


class Item(SimpleNamespace):
    def __init__(self, idname, key, **kwargs):
        super().__init__(**{
            "idname": idname, "type": key, "value": "PRESS", "any": False, "shift": 0, "ctrl": 0,
            "alt": 0, "oskey": 0, "key_modifier": "NONE", "direction": "ANY", "repeat": False,
            "active": True, "map_type": "KEYBOARD", "properties": None, **kwargs})


class Items(list):
    def new(self, idname, key, value):
        self.append(Item(idname, key, value=value))
        return self[-1]


def keyconfigs(*items):
    keymap = SimpleNamespace(name="Object Mode", space_type="EMPTY", region_type="WINDOW",
                             is_modal=False, keymap_items=Items(items))
    return SimpleNamespace(user=SimpleNamespace(keymaps=[keymap]))


def change(old, new):
    def data(item):
        return item and keymap_data._with_map_type(item, False)
    return [{"name": "Object Mode", "space": "EMPTY", "region": "WINDOW",
             "changes": [{"old": data(old), "new": data(new)}]}]


def keys(configs):
    return [(item.idname, item.type) for item in configs.user.keymaps[0].keymap_items]


class TestShortcutChanges:
    @pytest.mark.parametrize("old, new, expected", [
        (Item("select", "A"), Item("select", "F1"), [("select", "F1"), ("mixar", "M")]),
        (Item("select", "A"), None, [("mixar", "M")]),
        (None, Item("mine", "F2"), [("select", "A"), ("mixar", "M"), ("mine", "F2")]),
    ])
    def test_applies_once_and_leaves_the_rest_alone(self, old, new, expected):
        here = keyconfigs(Item("select", "A"), Item("mixar", "M"))
        counts = keymap_data.apply_changes(here, change(old, new))
        assert (counts["applied"], keys(here)) == (1, expected)
        again = keymap_data.apply_changes(here, change(old, new))
        assert (again["applied"], again["already"], keys(here)) == (0, 1, expected)

    def test_a_shortcut_mixar_replaced_is_not_guessed_at(self):
        here = keyconfigs(Item("mixar", "A"))
        counts = keymap_data.apply_changes(here, change(Item("select", "A"), Item("select", "F1")))
        assert (counts["skipped"], keys(here)) == (1, [("mixar", "A")])

    def test_a_missing_keymap_is_skipped(self):
        data = change(None, Item("mine", "F2"))
        data[0]["name"] = "Gone"
        assert keymap_data.apply_changes(keyconfigs(), data)["skipped"] == 1


# ---------------------------------------------------------------------------
# The background reader
# ---------------------------------------------------------------------------


class TestReader:
    """A stand-in worker, run as a real process."""

    def read(self, tmp_path, script, *, loaded=True):
        import sys

        source = make_preferences(tmp_path, "3.6")
        worker = tmp_path / "worker.py"
        marker = """print('blend | Read prefs: "' + plan['userpref'] + '"', flush=True)\n"""
        worker.write_text("import json, os, sys\nplan = json.load(open(sys.argv[-1]))\n"
                          + (marker if loaded else "") + script)
        return prefs_worker.read_preferences(
            source, keymaps=True, theme=False, command=[sys.executable, str(worker)])

    def test_works_on_a_copy_in_its_own_profile(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MIXAR_USER_CONFIG", str(tmp_path / "real"))
        result = self.read(tmp_path, (
            "open(plan['userpref'], 'w').write('changed')\n"
            "env = {k: v for k, v in os.environ.items() if k.startswith(('MIXAR_USER_', 'BLENDER_USER_'))}\n"
            "json.dump({'env': env, 'keymaps': plan['keymaps'], 'theme': plan['theme']},"
            " open(plan['result'], 'w'))"))
        assert (tmp_path / "3.6" / PREFERENCES_FILE).read_bytes() == b"prefs"
        assert set(result["env"]) == {"MIXAR_USER_RESOURCES", "BLENDER_USER_RESOURCES"}
        assert str(tmp_path / "real") not in result["env"].values()
        assert (result["keymaps"], result["theme"]) == (True, False)

    def test_a_crash_after_the_first_part_keeps_it(self, tmp_path):
        result = self.read(tmp_path, (
            "f = open(plan['result'], 'w'); json.dump({'keymaps': 1}, f); f.close()\n"
            "os._exit(11)"))
        assert result == {"keymaps": 1}

    def test_no_result_is_an_error(self, tmp_path):
        with pytest.raises(prefs_worker.PreferencesUnreadable):
            self.read(tmp_path, "sys.exit(3)")

    @pytest.mark.parametrize("marker", ["", 'Read prefs: "/other/profile/config/mixar_userpref.blend"'])
    def test_factory_fallback_is_rejected_even_with_valid_json(self, tmp_path, marker):
        with pytest.raises(prefs_worker.PreferencesUnreadable):
            self.read(tmp_path, (
                f"print({marker!r})\n"
                "json.dump({'keymaps': {'preset': 'Blender'}, 'theme': {'values': {}}},"
                " open(plan['result'], 'w'))"), loaded=False)

    def test_the_app_starts_with_the_old_file_as_its_own(self, tmp_path):
        """Mixar ignores Blender's file name, and answers with its defaults."""
        header = (REPO / "src/source/blender/blenkernel/BKE_appdir.hh").read_text(encoding="utf-8")
        assert f'MIXAR_USERPREF_FILE "{MIXAR_PREFERENCES_FILE.split("/")[-1]}"' in header
        result = self.read(tmp_path, (
            f"path = os.path.join(os.environ['MIXAR_USER_RESOURCES'], {MIXAR_PREFERENCES_FILE!r})\n"
            "json.dump({'keymaps': open(path).read()}, open(plan['result'], 'w'))"))
        assert result == {"keymaps": "prefs"}

    def test_preferences_load_at_startup_not_by_operator(self):
        """``wm.read_userpref`` crashes a background app once the old 3D mouse
        settings differ, and ``--factory-startup`` skips the file."""
        assert "--factory-startup" not in prefs_worker.worker_command("mixar")
        assert "read_userpref" not in prefs_worker.SCRIPT.read_text(encoding="utf-8")

    def test_native_read_confirmation_uses_the_worker_path(self, tmp_path):
        from pathlib import PureWindowsPath

        log = tmp_path / "worker.log"
        target = PureWindowsPath(r"C:\Users\A B\Temp\mixar_prefs_123\profile\config\mixar_userpref.blend")
        log.write_bytes(f'00:00.123  blend            | Read prefs: "{target}"\r\n'.encode())
        assert prefs_worker._loaded_preferences(log, target)
        assert not prefs_worker._loaded_preferences(log, target.with_name("userpref.blend"))

    def test_a_theme_from_before_5_0_gets_its_own_start(self, tmp_path, monkeypatch, saved_by_3_0):
        source = make_preferences(tmp_path, "3.0", saved_by_3_0)
        asked = []

        def ask(userpref, _dir, _command, **parts):
            asked.append((userpref[:12], parts))
            return {name: {"values": {"wire": [0, 0, 0], "new_color": [0, 0, 0]}}
                    for name, wanted in parts.items() if wanted}

        monkeypatch.setattr(prefs_worker, "_ask", ask)
        result = prefs_worker.read_preferences(source, keymaps=True, theme=True, command=[])
        assert asked == [(b"BLENDER-v300", {"keymaps": True, "theme": False}),
                         (b"BLENDER-v500", {"keymaps": False, "theme": True})]
        assert result["theme"] == {"values": {"wire": [0, 0, 0]}, "partial": True}

    def test_a_damaged_theme_does_not_cost_the_keymaps(self, tmp_path, monkeypatch, saved_by_3_0):
        source = make_preferences(tmp_path, "3.0", saved_by_3_0[:5000])
        monkeypatch.setattr(prefs_worker, "_ask", lambda *_a, **_parts: {"keymaps": {}})
        result = prefs_worker.read_preferences(source, keymaps=True, theme=True, command=[])
        assert result["keymaps"] == {} and "error" in result["theme"]
