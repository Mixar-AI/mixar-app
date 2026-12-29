# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A hub export works whatever the scene is called.

The scene's name is part of the exported file's name. "Kitchen / Day" pointed
at a folder of its own, Windows refuses ``:`` and ``?``, and a name may be
longer than any file system takes.
"""

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from mixar.modules.connector.core import unreal_export


@pytest.fixture
def export(tmp_path, monkeypatch):
    def write(_fmt, filepath):
        with open(filepath, "wb") as handle:
            handle.write(b"mesh")
        return {"FINISHED"}

    monkeypatch.setattr(unreal_export, "_run_operator", write)
    monkeypatch.setattr(unreal_export, "_select_export_objects", lambda _names: ["Cube"])
    context = unreal_export.bpy.context
    monkeypatch.setattr(context.view_layer.objects, "active", None)
    monkeypatch.setattr(context, "selected_objects", [])

    def run(name):
        monkeypatch.setattr(context.scene, "name", name)
        return unreal_export.export_scene_for_unreal("glb", directory=str(tmp_path / "out"))

    return run


@pytest.mark.parametrize("name", ["Kitchen / Day", "Shot 1: what?", "..\\..\\up", "/"])
def test_a_scene_name_never_leaves_the_export_folder(export, tmp_path, name):
    result = export(name)
    assert os.listdir(tmp_path / "out") == [result["filename"]]
    assert result["filepath"] == str(tmp_path / "out" / result["filename"])
    assert result["bytes"] == 4
    assert not re.search(r'[\\/:*?"<>|]', result["filename"])


@pytest.mark.parametrize("name", ["Scene", "Living room.001", "Küche", "キッチン"])
def test_an_ordinary_name_is_kept(export, name):
    assert re.fullmatch(re.escape(name) + r"_\d{8}T\d{6}Z\.glb", export(name)["filename"])


@pytest.mark.parametrize("name", ["x" * 255, "家" * 85])
def test_a_long_name_is_cut(export, name):
    filename = export(name)["filename"]
    assert filename.startswith(name[:50] + "_") and len(filename.encode()) < 255


@pytest.mark.parametrize("name", ["CON.001", "com1.demo", "aux .part", "LPT².003"])
def test_windows_device_stems_are_escaped(export, name):
    assert export(name)["filename"].startswith("_" + name)


def test_two_exports_in_one_second_keep_both_files(export, monkeypatch):
    monkeypatch.setattr(unreal_export, "datetime", Mock(now=lambda tz: datetime(2026, 1, 1, tzinfo=timezone.utc)))
    first = Path(export("Shot+A")["filepath"])
    first.write_bytes(b"first mesh")
    second = Path(export("Shot_A")["filepath"])
    assert first != second
    assert first.read_bytes() == b"first mesh" and second.read_bytes() == b"mesh"


def test_cancelled_export_leaves_no_placeholder(export, monkeypatch, tmp_path):
    monkeypatch.setattr(unreal_export, "_run_operator", lambda *args: {"CANCELLED"})
    with pytest.raises(RuntimeError, match="CANCELLED"):
        export("Shot")
    assert not list((tmp_path / "out").iterdir())


def test_export_restores_an_empty_active_selection(export, monkeypatch):
    objects = unreal_export.bpy.context.view_layer.objects

    def select(_names):
        objects.active = object()
        return [objects.active]

    monkeypatch.setattr(unreal_export, "_select_export_objects", select)
    export("Scene")
    assert objects.active is None
